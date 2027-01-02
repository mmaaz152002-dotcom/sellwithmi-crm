import { CardGridSkeleton, TableSkeleton, SkeletonBlock } from "./PageLoading";
import { createPortal } from "react-dom";
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive, ArchiveRestore, BarChart3, CalendarClock, CheckCircle2, Copy,
  ArrowLeft, Pause, Play, Plus, Rocket, Search, Send, TriangleAlert, X,
  XCircle,
} from "lucide-react";
import { api, type Paginated } from "../lib/api";
import { useAvailableIdentities, type AvailableIdentity } from "../lib/email";
import { estimatePace, isoToLocalInput, localInputToIso } from "../lib/campaignPace";
import { EmailBlockEditor, type EditorValue } from "./EmailBlockEditor";
import { EmailPreviewPanel } from "./EmailTemplates";

/* Professional campaigns: Audience -> Content (block editor) -> Schedule
   (immediate / scheduled / paced daily) -> Review checklist + launch
   confirmation. List with status chips, rates and progress; detail report
   with funnel, per-day chart, top links, device/client and recipient
   activity. All numbers come from the API; the pace estimate mirrors the
   server rules (lib/campaignPace) and is confirmed by pace-preview. */

export type CampaignStats = {
  total: number; queued: number; sent: number; delivered: number;
  opened: number; clicked: number; replied: number; bounced: number;
  complained: number; unsubscribed: number; failed: number; skipped: number;
  open_rate: number; click_rate: number; bounce_rate: number;
  unsubscribe_rate: number;
};
export type CampaignProgress = {
  total: number; sent: number; remaining: number; percent: number;
  by_status: Record<string, number>; next_batch_at: string | null;
  eta_finish_at: string | null; sent_today: number;
  pace_cap_today: number | null; account_cap_today: number | null;
  account_sent_today: number | null; per_day: number | null; send_mode: string;
};
export type Audience = {
  include: { all_subscribed: boolean; list_ids: string[]; tag_ids: string[];
    segment_ids: string[]; lifecycle_stages: string[];
    custom_filter: { match: string;
      conditions: { field: string; op: string; value: unknown }[] } };
  exclude: { tag_ids: string[]; list_ids: string[]; segment_ids: string[];
    lifecycle_stages: string[]; already_sent_campaign_ids: string[] };
};
export type Campaign = {
  id: string; name: string; status: string; sending_account_id?: string | null;
  email_identity_id?: string | null; subject: string; subject_b?: string | null;
  ab_split_percent: number; body_html: string; body_text: string;
  design_json?: string | null; preheader?: string | null;
  audience: Audience; audience_mode: string; audience_count: number;
  scheduled_at?: string | null; sent_at?: string | null; send_mode: string;
  pace_per_day?: number | null; pace_start_date?: string | null;
  pace_time: string; pace_timezone: string; pace_weekdays_only: boolean;
  pace_spread_hours: number; pace_ramp_amount: number;
  pace_ramp_percent: number; pace_cap?: number | null;
  launched_at?: string | null; completed_at?: string | null;
  archived: boolean; test_sent_at?: string | null; test_sent_to?: string | null;
  sender?: { id: string; name: string; from_name: string; from_email: string;
    reply_to?: string | null; is_active: boolean; health_status: string;
    daily_limit: number; effective_daily_cap: number; sent_today: number } | null;
  progress: CampaignProgress; stats: CampaignStats; created_at: string;
  updated_at?: string;
  source?: string;
};
type Named = { id: string; name: string; contact_count?: number };
type CustomField = { id: string; key: string; label: string; field_type: string };
type SenderOption = { id: string; identity_id: string; name: string;
  from_email: string; is_default: boolean };
type Breakdown = { matched: number; duplicates_removed: number;
  excluded_by_rules: number; already_sent: number; unsubscribed: number;
  ineligible_status: number; suppressed: number; duplicate_email: number;
  final: number; estimated_removed: number };
type PaceSummary = { total: number; sending_days: number; finish_date: string | null;
  start_at: string | null; finish_at: string | null; effective_per_day: number | null;
  account_cap_today: number | null; batches: { date: string; count: number;
    cap: number | null; effective_cap: number | null }[] };
/* Pace numbers are strings in the form so fields can be cleared while
   typing (Number("") === 0 would snap back and block editing). */
type Plan = { send_mode: string; scheduled_at: string; pace_per_day: string;
  pace_start_date: string; pace_time: string; pace_timezone: string;
  pace_weekdays_only: boolean; pace_spread_hours: string;
  pace_ramp_amount: string; pace_ramp_percent: string; pace_cap: string };

const LIFECYCLES = ["lead", "mql", "sql", "opportunity", "customer", "churned", "partner"];
const TIMEZONES = ["Europe/Budapest", "Europe/London", "Europe/Berlin",
  "Europe/Paris", "Europe/Warsaw", "Europe/Bucharest", "Europe/Istanbul",
  "Asia/Dubai", "Asia/Karachi", "America/New_York", "America/Chicago",
  "America/Los_Angeles", "UTC"];
const STATUSES = ["draft", "scheduled", "sending", "paused", "sent", "cancelled"];

const emptyAudience = (): Audience => ({
  include: { all_subscribed: true, list_ids: [], tag_ids: [], segment_ids: [],
    lifecycle_stages: [], custom_filter: { match: "all", conditions: [] } },
  exclude: { tag_ids: [], list_ids: [], segment_ids: [],
    lifecycle_stages: [], already_sent_campaign_ids: [] },
});
const defaultPlan = (tz: string): Plan => ({
  send_mode: "immediate", scheduled_at: "", pace_per_day: "1000",
  pace_start_date: "", pace_time: "09:00", pace_timezone: tz || "Europe/Budapest",
  pace_weekdays_only: true, pace_spread_hours: "0", pace_ramp_amount: "",
  pace_ramp_percent: "", pace_cap: "",
});
const planFromCampaign = (c: Campaign): Plan => ({
  send_mode: c.send_mode || "immediate",
  // Convert the UTC instant to viewer-local for datetime-local; slicing
  // the ISO string would shift the displayed (and re-saved) send time.
  scheduled_at: isoToLocalInput(c.scheduled_at),
  pace_per_day: c.pace_per_day ? String(c.pace_per_day) : "1000",
  pace_start_date: c.pace_start_date || "",
  pace_time: c.pace_time || "09:00", pace_timezone: c.pace_timezone || "Europe/Budapest",
  pace_weekdays_only: Boolean(c.pace_weekdays_only),
  pace_spread_hours: String(c.pace_spread_hours || 0),
  pace_ramp_amount: c.pace_ramp_amount ? String(c.pace_ramp_amount) : "",
  pace_ramp_percent: c.pace_ramp_percent ? String(c.pace_ramp_percent) : "",
  pace_cap: c.pace_cap ? String(c.pace_cap) : "",
});
const planPayload = (p: Plan) => ({
  send_mode: p.send_mode,
  scheduled_at: p.send_mode === "scheduled"
    ? localInputToIso(p.scheduled_at) : null,
  pace_per_day: p.send_mode === "paced" ? Number(p.pace_per_day) || null : null,
  pace_start_date: p.pace_start_date || null, pace_time: p.pace_time,
  pace_timezone: p.pace_timezone, pace_weekdays_only: p.pace_weekdays_only,
  pace_spread_hours: Number(p.pace_spread_hours) || 0,
  pace_ramp_amount: Number(p.pace_ramp_amount) || 0,
  pace_ramp_percent: Number(p.pace_ramp_percent) || 0,
  pace_cap: p.pace_cap ? Number(p.pace_cap) : null,
});
const fmtDate = (v?: string | null) => v
  ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" })
      .format(new Date(v)) : "—";
const fmtDay = (v?: string | null) => v
  ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium" })
      .format(new Date(`${v}T12:00:00`)) : "—";
const num = (n: number) => new Intl.NumberFormat().format(n);

const chipClass = (s: string) =>
  ["sent", "delivered"].includes(s) ? "bg-[#E3FAF5] text-[#007A38]"
  : ["cancelled", "bounced", "failed"].includes(s) ? "bg-[#FEE2E2] text-[#B91C1C]"
  : s === "sending" ? "bg-[#DBEAFE] text-[#1D4ED8]"
  : s === "paused" ? "bg-[#FEF3C7] text-[#92400E]"
  : "bg-[#F0F2F1] text-[#555]";
export const StatusChip = ({ s }: { s: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${chipClass(s)}`}>
    {s.replaceAll("_", " ")}</span>;

function Field({ label, children, hint }: { label: string;
  children: React.ReactNode; hint?: string }) {
  return <label className="block text-sm">
    <span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div>
    {hint && <span className="block text-xs text-[#777] mt-1">{hint}</span>}
  </label>;
}

function Modal({ title, onClose, children, wide }: { title: string;
  onClose: () => void; children: React.ReactNode; wide?: boolean }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className={`bg-white rounded-[20px] w-full ${wide ? "max-w-6xl" : "max-w-2xl"} max-h-[94dvh] overflow-y-auto p-6`}>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>{children}
    </div></div>;
}

function ChipMulti({ label, options, value, onChange, emptyText }: {
  label: string; options: Named[]; value: string[];
  onChange: (v: string[]) => void; emptyText?: string }) {
  const toggle = (id: string) => onChange(
    value.includes(id) ? value.filter(v => v !== id) : [...value, id]);
  return <div>
    <div className="text-sm font-semibold text-[#555] mb-1.5">{label}</div>
    {options.length === 0
      ? <p className="text-xs text-[#777]">{emptyText || "None yet."}</p>
      : <div className="flex flex-wrap gap-1.5">{options.map(o =>
        <button key={o.id} type="button" aria-pressed={value.includes(o.id)}
          onClick={() => toggle(o.id)}
          className={`px-3 py-1.5 rounded-full text-[13px] font-semibold border ${value.includes(o.id)
            ? "bg-[#2E2E2E] text-white border-[#2E2E2E]"
            : "bg-white border-[#E5E7EB] hover:border-[#00B14F]"}`}>
          {o.name}{o.contact_count !== undefined ? ` (${num(o.contact_count)})` : ""}
        </button>)}</div>}
  </div>;
}

function useDebounced<T>(value: T, ms = 400): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return debounced;
}

const toSenderOptions = (items: AvailableIdentity[] | undefined): SenderOption[] =>
  (items ?? []).flatMap(i => i.sending_account_id
    ? [{ id: i.sending_account_id, identity_id: i.identity_id, name: i.name,
         from_email: i.from_email, is_default: i.is_default }] : []);

/* ---------------- Schedule / pace fields ---------------- */
function ScheduleFields({ businessId, plan, setPlan, count, accountId }: {
  businessId: string; plan: Plan; setPlan: (p: Plan) => void;
  count: number; accountId: string }) {
  const set = (patch: Partial<Plan>) => setPlan({ ...plan, ...patch });
  const payload = useMemo(() => ({ count, sending_account_id: accountId || null,
    ...planPayload(plan) }), [count, accountId, plan]);
  const debounced = useDebounced(payload, 450);
  const preview = useQuery({
    queryKey: ["campaign-pace-preview", businessId, debounced],
    queryFn: () => api.post<PaceSummary>(
      `/api/v1/businesses/${businessId}/email/campaigns/pace-preview`, debounced),
    enabled: plan.send_mode === "paced" && count > 0, retry: false,
  });
  const local = estimatePace(count, {
    sendMode: plan.send_mode as "immediate" | "scheduled" | "paced",
    perDay: Number(plan.pace_per_day) || 0, startDate: plan.pace_start_date,
    weekdaysOnly: plan.pace_weekdays_only,
    rampAmount: Number(plan.pace_ramp_amount) || 0,
    rampPercent: Number(plan.pace_ramp_percent) || 0,
    paceCap: plan.pace_cap ? Number(plan.pace_cap) : null,
    accountCap: preview.data?.account_cap_today ?? null,
  });
  const summary = preview.data;
  const modes = [
    ["immediate", "Send immediately", "Everyone as soon as you launch (account daily cap still applies)."],
    ["scheduled", "Schedule once", "Everyone at one date and time."],
    ["paced", "Paced daily", "A fixed amount per day until the audience is done — best for large lists and warmup."],
  ] as const;
  return <div className="space-y-4">
    <div className="grid sm:grid-cols-3 gap-3" role="radiogroup" aria-label="Sending mode">
      {modes.map(([id, title, text]) =>
        <button key={id} type="button" role="radio" aria-checked={plan.send_mode === id}
          onClick={() => set({ send_mode: id })}
          className={`text-left rounded-2xl border p-4 ${plan.send_mode === id
            ? "border-[#00B14F] bg-[#E3FAF5]" : "border-[#E5E7EB] bg-white hover:border-[#00B14F]"}`}>
          <div className="font-semibold text-sm flex items-center gap-2">
            {id === "paced" && <CalendarClock size={16} className="text-[#007A38]" />}
            {id === "immediate" && <Rocket size={16} className="text-[#007A38]" />}
            {id === "scheduled" && <Send size={16} className="text-[#007A38]" />}
            {title}</div>
          <p className="text-xs text-[#555] mt-1">{text}</p>
        </button>)}
    </div>
    {plan.send_mode === "scheduled" &&
      <div className="max-w-sm"><Field label="Send at">
        <input type="datetime-local" className="input" value={plan.scheduled_at}
          onChange={e => set({ scheduled_at: e.target.value })} /></Field></div>}
    {plan.send_mode === "paced" && <>
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <Field label="Recipients per day" hint="e.g. 1,000/day for a 20,000 audience = 20 sending days">
          <input type="number" min={1} className="input" value={plan.pace_per_day}
            placeholder="1000"
            onChange={e => set({ pace_per_day: e.target.value })} /></Field>
        <Field label="Start date">
          <input type="date" className="input" value={plan.pace_start_date}
            onChange={e => set({ pace_start_date: e.target.value })} /></Field>
        <Field label="Start time">
          <input type="time" className="input" value={plan.pace_time}
            onChange={e => set({ pace_time: e.target.value })} /></Field>
        <Field label="Timezone">
          <select className="input" value={plan.pace_timezone}
            onChange={e => set({ pace_timezone: e.target.value })}>
            {[...new Set([plan.pace_timezone, ...TIMEZONES])].map(tz =>
              <option key={tz} value={tz}>{tz}</option>)}
          </select></Field>
        <Field label="Delivery within the day"
          hint="Burst sends the batch at the start time; spread distributes it evenly.">
          <select className="input" value={plan.pace_spread_hours}
            onChange={e => set({ pace_spread_hours: e.target.value })}>
            <option value={0}>Burst at start time</option>
            {[1, 2, 4, 6, 8, 12].map(h =>
              <option key={h} value={h}>Spread over {h} hour{h > 1 ? "s" : ""}</option>)}
          </select></Field>
        <Field label="Ramp up per day (+ recipients)" hint="Optional warmup ramp">
          <input type="number" min={0} className="input" value={plan.pace_ramp_amount}
            placeholder="0"
            onChange={e => set({ pace_ramp_amount: e.target.value })} /></Field>
        <Field label="Ramp up per day (+ %)">
          <input type="number" min={0} className="input" value={plan.pace_ramp_percent}
            placeholder="0"
            onChange={e => set({ pace_ramp_percent: e.target.value })} /></Field>
        <Field label="Maximum per day (cap)" hint="Ramp never exceeds this">
          <input type="number" min={1} className="input" value={plan.pace_cap}
            placeholder="No cap" onChange={e => set({ pace_cap: e.target.value })} /></Field>
      </div>
      <label className="flex items-center gap-2 text-sm font-medium">
        <input type="checkbox" checked={plan.pace_weekdays_only}
          onChange={e => set({ pace_weekdays_only: e.target.checked })} />
        Weekdays only (skip Saturday &amp; Sunday)
      </label>
      <div className="rounded-2xl bg-[#F7F7F7] border border-[#E5E7EB] p-4 text-sm"
        aria-live="polite">
        {count === 0
          ? <span className="text-[#777]">Pick an audience to see the finish estimate.</span>
          : <>
            <span className="font-semibold">{num(count)} recipients</span>
            {" at "}<span className="font-semibold">
              {num(summary?.effective_per_day ?? local.effectivePerDay ?? (Number(plan.pace_per_day) || 0))}/day</span>
            {" = "}<span className="font-semibold">
              {summary?.sending_days ?? local.sendingDays} sending day(s)</span>
            {", finishing "}<span className="font-semibold">
              {fmtDay(summary?.finish_date ?? local.finishDate)}</span>
            {plan.pace_weekdays_only ? " (weekdays only)" : ""}.
            {summary?.account_cap_today !== null && summary?.account_cap_today !== undefined
              && summary.account_cap_today < (Number(plan.pace_per_day) || 0) &&
              <span className="block text-[#92400E] mt-1">
                Your sending account cap is {num(summary.account_cap_today)}/day
                (daily limit / warmup) — the lower cap wins, overflow moves to
                the next day.</span>}
            {summary && summary.batches.length > 0 &&
              <span className="block text-xs text-[#555] mt-2">
                {summary.batches.slice(0, 7).map(b =>
                  `${fmtDay(b.date)}: ${num(b.count)}`).join(" · ")}
                {summary.batches.length > 7 ? " · …" : ""}</span>}
            {preview.error &&
              <span className="block text-[#B91C1C] mt-1">
                {(preview.error as Error).message}
                <button type="button" className="btn-ghost text-xs ml-2"
                  onClick={() => preview.refetch()}>Retry</button></span>}
          </>}
      </div>
    </>}
  </div>;
}

/* ---------------- Audience builder ---------------- */
function AudienceFields({ businessId, audience, setAudience, lists, tags,
  segments, campaigns, customFields }: {
  businessId: string; audience: Audience; setAudience: (a: Audience) => void;
  lists: Named[]; tags: Named[]; segments: Named[]; campaigns: Campaign[];
  customFields: CustomField[] }) {
  const inc = audience.include, exc = audience.exclude;
  const setInc = (patch: Partial<Audience["include"]>) =>
    setAudience({ ...audience, include: { ...inc, ...patch } });
  const setExc = (patch: Partial<Audience["exclude"]>) =>
    setAudience({ ...audience, exclude: { ...exc, ...patch } });
  const debounced = useDebounced(audience, 400);
  const preview = useQuery({
    queryKey: ["campaign-audience-preview", businessId, debounced],
    queryFn: () => api.post<{ count: number; breakdown: Breakdown }>(
      `/api/v1/businesses/${businessId}/email/campaigns/audience-preview`,
      { audience: debounced }),
    retry: false,
  });
  const b = preview.data?.breakdown;
  const conditions = inc.custom_filter.conditions;
  const setConditions = (next: typeof conditions) =>
    setInc({ custom_filter: { ...inc.custom_filter, conditions: next } });
  const sentCampaigns = campaigns.filter(c =>
    ["sent", "sending", "paused", "cancelled"].includes(c.status))
    .map(c => ({ id: c.id, name: c.name }));
  return <div className="space-y-5">
    <div className="grid lg:grid-cols-[1fr_300px] gap-5 items-start">
      <div className="space-y-5">
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" checked={inc.all_subscribed}
            onChange={e => setInc({ all_subscribed: e.target.checked })} />
          <span><span className="font-semibold">All subscribed contacts</span>
            <span className="block text-xs text-[#777]">
              Combined (union) with any lists/tags/segments below; duplicates
              are removed automatically.</span></span>
        </label>
        <ChipMulti label="Lists" options={lists} value={inc.list_ids}
          onChange={v => setInc({ list_ids: v })} emptyText="No lists yet — create them in Contacts." />
        <ChipMulti label="Tags" options={tags} value={inc.tag_ids}
          onChange={v => setInc({ tag_ids: v })} emptyText="No tags yet." />
        <ChipMulti label="Segments" options={segments} value={inc.segment_ids}
          onChange={v => setInc({ segment_ids: v })} emptyText="No segments yet." />
        <ChipMulti label="Lifecycle stages (filter)"
          options={LIFECYCLES.map(s => ({ id: s, name: s }))}
          value={inc.lifecycle_stages}
          onChange={v => setInc({ lifecycle_stages: v })} />
        <div>
          <div className="flex items-center gap-2 mb-2">
            <span className="text-sm font-semibold text-[#555]">Custom filter</span>
            <select className="input !w-auto !h-8 text-xs"
              value={inc.custom_filter.match} aria-label="Custom filter match"
              onChange={e => setInc({ custom_filter:
                { ...inc.custom_filter, match: e.target.value } })}>
              <option value="all">Match all</option>
              <option value="any">Match any</option>
            </select>
            <button type="button" className="btn-ghost text-xs"
              onClick={() => setConditions([...conditions,
                { field: "lifecycle_stage", op: "eq", value: "lead" }])}>
              <Plus size={13} className="inline" /> Condition</button>
          </div>
          <div className="space-y-2">{conditions.map((cond, i) =>
            <div key={i} className="flex flex-wrap gap-2">
              <select className="input !w-auto flex-1 min-w-[160px]" value={cond.field}
                aria-label="Filter field"
                onChange={e => setConditions(conditions.map((c, j) =>
                  j === i ? { ...c, field: e.target.value } : c))}>
                {["lifecycle_stage", "lead_score", "source", "country", "city",
                  "language", "email_status"].map(f =>
                  <option key={f} value={f}>{f.replaceAll("_", " ")}</option>)}
                {customFields.map(f =>
                  <option key={f.id} value={`custom:${f.key}`}>{f.label} (custom)</option>)}
              </select>
              <select className="input !w-auto" value={cond.op} aria-label="Filter operator"
                onChange={e => setConditions(conditions.map((c, j) =>
                  j === i ? { ...c, op: e.target.value } : c))}>
                <option value="eq">is</option><option value="neq">is not</option>
                <option value="contains">contains</option>
                <option value="gte">≥</option><option value="lte">≤</option>
              </select>
              <input className="input !w-auto flex-1 min-w-[140px]"
                value={String(cond.value ?? "")} aria-label="Filter value"
                onChange={e => setConditions(conditions.map((c, j) =>
                  j === i ? { ...c, value: e.target.value } : c))} />
              <button type="button" className="btn-ghost text-xs"
                onClick={() => setConditions(conditions.filter((_, j) => j !== i))}>
                Remove</button>
            </div>)}</div>
        </div>
        <div className="border-t border-[#E5E7EB] pt-4 space-y-4">
          <h3 className="font-semibold text-sm">Exclusions</h3>
          <ChipMulti label="Exclude tags" options={tags} value={exc.tag_ids}
            onChange={v => setExc({ tag_ids: v })} />
          <ChipMulti label="Exclude lists" options={lists} value={exc.list_ids}
            onChange={v => setExc({ list_ids: v })} />
          <ChipMulti label="Exclude lifecycle stages"
            options={LIFECYCLES.map(s => ({ id: s, name: s }))}
            value={exc.lifecycle_stages}
            onChange={v => setExc({ lifecycle_stages: v })} />
          <ChipMulti label="Already received campaign (exclude)"
            options={sentCampaigns} value={exc.already_sent_campaign_ids}
            onChange={v => setExc({ already_sent_campaign_ids: v })}
            emptyText="No sent campaigns yet." />
          <p className="text-xs text-[#777]">
            Suppressed, unsubscribed and bounced contacts are always excluded —
            at audience build and again at send time.</p>
        </div>
      </div>
      <aside className="rounded-2xl bg-[#F7F7F7] border border-[#E5E7EB] p-4 lg:sticky lg:top-4"
        aria-live="polite">
        <div className="text-xs font-semibold uppercase tracking-wide text-[#777]">
          Live audience</div>
        {preview.isFetching && !b
          ? <div className="text-sm text-[#777] mt-2">Counting…</div>
          : preview.error
            ? <div className="text-sm text-[#B91C1C] mt-2">
                {(preview.error as Error).message}
                <button type="button" className="btn-ghost text-xs ml-2"
                  onClick={() => preview.refetch()}>Retry</button></div>
            : b && <>
              <div className="text-3xl font-semibold mt-1">{num(b.final)}</div>
              <div className="text-sm text-[#555]">recipients will be queued</div>
              <dl className="text-[13px] mt-3 space-y-1 text-[#555]">
                <div className="flex justify-between"><dt>Matched</dt><dd>{num(b.matched)}</dd></div>
                <div className="flex justify-between"><dt>Duplicates removed</dt>
                  <dd>−{num(b.duplicates_removed + b.duplicate_email)}</dd></div>
                <div className="flex justify-between"><dt>Excluded by rules</dt>
                  <dd>−{num(b.excluded_by_rules)}</dd></div>
                <div className="flex justify-between"><dt>Already sent</dt>
                  <dd>−{num(b.already_sent)}</dd></div>
                <div className="flex justify-between"><dt>Unsubscribed</dt>
                  <dd>−{num(b.unsubscribed)}</dd></div>
                <div className="flex justify-between"><dt>Suppressed / bounced</dt>
                  <dd>−{num(b.suppressed + b.ineligible_status)}</dd></div>
              </dl>
            </>}
      </aside>
    </div>
  </div>;
}

/* ---------------- Campaign wizard ---------------- */
type ReviewData = {
  items: { key: string; label: string; status: string; detail: string;
    blocking: boolean }[];
  ready: boolean; audience_count: number; breakdown: Breakdown;
  schedule: PaceSummary; campaign: Campaign;
};

function CampaignWizard({ businessId, initial, accounts, lists, tags, segments,
  campaigns, customFields, businessTimezone, onClose, onLaunched }: {
  businessId: string; initial?: Campaign; accounts: SenderOption[];
  lists: Named[]; tags: Named[]; segments: Named[]; campaigns: Campaign[];
  customFields: CustomField[]; businessTimezone: string;
  onClose: () => void; onLaunched: (c: Campaign) => void }) {
  const qc = useQueryClient();
  const [step, setStep] = useState(0);
  const [saved, setSaved] = useState<Campaign | undefined>(initial);
  const [name, setName] = useState(initial?.name || "");
  const [accountId, setAccountId] = useState(initial?.sending_account_id || "");
  const accountsKey = accounts.map(a => a.id).join(",");
  useEffect(() => {
    if (accounts.length && !accounts.some(a => a.id === accountId))
      setAccountId((accounts.find(a => a.is_default) ?? accounts[0]).id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountsKey]);
  const [subject, setSubject] = useState(initial?.subject || "");
  const [subjectB, setSubjectB] = useState(initial?.subject_b || "");
  const [editorValue, setEditorValue] = useState<EditorValue | null>(null);
  const html = editorValue?.bodyHtml ?? initial?.body_html ?? "";
  const text = editorValue?.bodyText ?? initial?.body_text ?? "";
  const [audience, setAudience] = useState<Audience>(
    initial?.audience || emptyAudience());
  const [audienceMode, setAudienceMode] = useState(
    initial?.audience_mode || "snapshot");
  const [plan, setPlan] = useState<Plan>(initial
    ? planFromCampaign(initial) : defaultPlan(businessTimezone));
  const [err, setErr] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [testTo, setTestTo] = useState("");
  const [testMsg, setTestMsg] = useState("");

  const debouncedAudience = useDebounced(audience, 400);
  const audiencePreview = useQuery({
    queryKey: ["campaign-audience-preview", businessId, debouncedAudience],
    queryFn: () => api.post<{ count: number; breakdown: Breakdown }>(
      `/api/v1/businesses/${businessId}/email/campaigns/audience-preview`,
      { audience: debouncedAudience }),
    retry: false,
  });
  const audienceCount = audiencePreview.data?.count ?? 0;

  const payload = () => ({
    name, sending_account_id: accountId || null, subject,
    subject_b: subjectB || null,
    ab_split_percent: initial?.ab_split_percent ?? 50,
    body_html: html, body_text: text,
    design_json: editorValue?.designJson ?? initial?.design_json ?? null,
    // Cleared preheader must stay cleared, not fall back to the saved one.
    preheader: editorValue ? editorValue.preheader || null
      : initial?.preheader ?? null,
    audience, audience_mode: audienceMode, ...planPayload(plan),
  });
  /* Saves are serialized through one queue: Save draft / Continue /
     autosave / test-send / launch can never run concurrently, so a new
     campaign is created exactly once and later saves PATCH it. Each
     queued save reads the latest form state when it actually runs. */
  const savedRef = useRef<Campaign | undefined>(initial);
  const payloadRef = useRef(payload);
  payloadRef.current = payload;
  const saveQueue = useRef<Promise<unknown>>(Promise.resolve());
  const [savingDraft, setSavingDraft] = useState(false);
  const saveDraft = (overrides?: Record<string, unknown>): Promise<Campaign> => {
    setSavingDraft(true);
    const run = saveQueue.current.catch(() => undefined).then(async () => {
      const body = { ...payloadRef.current(), ...overrides };
      const current = savedRef.current;
      const result = current
        ? await api.patch<Campaign>(
            `/api/v1/businesses/${businessId}/email/campaigns/${current.id}`, body)
        : await api.post<Campaign>(
            `/api/v1/businesses/${businessId}/email/campaigns`, body);
      savedRef.current = result;
      setSaved(result);
      qc.invalidateQueries({ queryKey: ["email"] });
      return result;
    });
    saveQueue.current = run;
    run.then(() => setSavingDraft(false), () => setSavingDraft(false));
    return run;
  };

  const save = useMutation({ mutationFn: saveDraft,
    onError: e => setErr(e instanceof Error ? e.message : "Save failed") });
  const review = useQuery({
    queryKey: ["campaign-review", businessId, saved?.id, saved?.updated_at],
    queryFn: () => api.get<ReviewData>(
      `/api/v1/businesses/${businessId}/email/campaigns/${saved!.id}/review`),
    enabled: step === 3 && Boolean(saved?.id), retry: false,
  });
  const goReview = async () => {
    setErr("");
    try {
      await saveDraft();
      setStep(3);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Save failed");
    }
  };
  const testSend = useMutation({
    mutationFn: async () => {
      const draft = await saveDraft();
      return api.post(`/api/v1/businesses/${businessId}/email/campaigns/${draft.id}/test-send`,
        { to_email: testTo });
    },
    onSuccess: () => { setTestMsg(`Test sent to ${testTo}`); review.refetch(); },
    onError: e => setTestMsg(e instanceof Error ? e.message : "Test send failed"),
  });
  const launch = useMutation({
    mutationFn: async () => {
      const draft = await saveDraft();
      return api.post<Campaign & { queued_recipients: number }>(
        `/api/v1/businesses/${businessId}/email/campaigns/${draft.id}/send`);
    },
    onSuccess: result => {
      qc.invalidateQueries({ queryKey: ["email"] });
      onLaunched(result);
    },
    onError: e => { setConfirming(false);
      setErr(e instanceof Error ? e.message : "Launch failed"); },
  });
  const busy = savingDraft || save.isPending || testSend.isPending
    || launch.isPending;
  const steps = ["Audience", "Content", "Schedule", "Review"];
  const sender = accounts.find(a => a.id === accountId);
  const r = review.data;
  return createPortal(<div className="fixed inset-0 z-40 bg-white flex flex-col"
    role="dialog" aria-modal="true"
    aria-label={initial ? `Edit campaign ${initial.name}` : "New campaign"}>
    {/* Sticky wizard header: back, name, steps, save/continue always visible */}
    <div className="flex items-center gap-2 px-3 sm:px-4 min-h-14 py-2 shrink-0 bg-white border-b border-[#E5E7EB]">
      <button type="button" className="btn-ghost text-sm !px-2.5 shrink-0"
        onClick={onClose} aria-label="Back to campaigns">
        <ArrowLeft size={16} /><span className="hidden md:inline">Campaigns</span>
      </button>
      <div className="min-w-0 max-w-[220px] hidden sm:block">
        <div className="font-semibold truncate">{name || "New campaign"}</div>
        <div className="text-xs text-[#777]">
          {saved ? "Draft saved" : "Not saved yet"}</div>
      </div>
      <span className="md:hidden text-[13px] font-semibold whitespace-nowrap"
        aria-label={`Step ${step + 1} of 4: ${steps[step]}`}>
        {step + 1}/4 {steps[step]}</span>
      <ol className="hidden md:flex gap-1 mx-auto overflow-x-auto" aria-label="Campaign steps">
        {steps.map((labelText, i) =>
          <li key={labelText} className="shrink-0">
            <button type="button" disabled={busy || (i === 3 && !name.trim())}
              onClick={() => i === 3 ? goReview() : setStep(i)}
              aria-current={step === i ? "step" : undefined}
              className={`px-3 py-1.5 rounded-full text-[13px] font-semibold whitespace-nowrap disabled:opacity-50 ${step === i
                ? "bg-[#2E2E2E] text-white"
                : "bg-white border border-[#E5E7EB] hover:border-[#00B14F]"}`}>
              {i + 1}. {labelText}</button>
          </li>)}
      </ol>
      <button type="button" className="btn-ghost text-sm shrink-0"
        disabled={!name.trim() || busy} onClick={() => save.mutate()}>
        {savingDraft ? "Saving…" : saved ? "Save draft" : "Save as draft"}</button>
      {step > 0 && <button type="button" className="btn-ghost text-sm shrink-0 hidden sm:inline-flex"
        disabled={busy} onClick={() => setStep(step - 1)}>Back</button>}
      {step < 2 && <button type="button" className="btn-primary text-sm shrink-0"
        disabled={!name.trim() || busy}
        title={!name.trim() ? "Name the campaign to continue" : undefined}
        onClick={() => setStep(step + 1)}>
        <span className="hidden md:inline">Continue to {steps[step + 1]}</span>
        <span className="md:hidden">Continue</span></button>}
      {step === 2 && <button type="button" className="btn-primary text-sm shrink-0"
        disabled={!name.trim() || busy} onClick={goReview}>
        <span className="hidden md:inline">Continue to Review</span>
        <span className="md:hidden">Review</span></button>}
      {step === 3 && <button type="button"
        className="btn-primary text-sm flex items-center gap-1 shrink-0"
        disabled={!r?.ready || busy} onClick={() => setConfirming(true)}>
        <Rocket size={15} />
        <span className="hidden md:inline">Launch campaign</span>
        <span className="md:hidden">Launch</span></button>}
    </div>
    {err && <div className="px-4 py-2 text-sm text-[#B91C1C] bg-[#FEE2E2] shrink-0"
      role="alert">{err}</div>}
    {!name.trim() && step === 0 &&
      <p className="px-4 pt-2 text-xs text-[#666] shrink-0">
        Name the campaign to continue to Content.</p>}


    {step === 0 && <div className="flex-1 min-h-0 overflow-y-auto"><div className="max-w-6xl mx-auto w-full px-4 py-5 space-y-5">
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Campaign name">
          <input className="input" value={name} autoFocus
            onChange={e => setName(e.target.value)}
            placeholder="e.g. January newsletter" /></Field>
        <Field label="Sender identity">
          <select className="input" value={accountId}
            onChange={e => setAccountId(e.target.value)}>
            <option value="">Select identity…</option>
            {accounts.map(a => <option key={a.id} value={a.id}>
              {a.name} ({a.from_email}){a.is_default ? " — default" : ""}</option>)}
          </select>
          {!accounts.length && <span className="block text-xs text-[#B91C1C] mt-1">
            No campaign identity assigned to you for this business — an
            Owner/Admin can assign one in Settings → Email.</span>}
        </Field>
      </div>
      <AudienceFields businessId={businessId} audience={audience}
        setAudience={setAudience} lists={lists} tags={tags} segments={segments}
        campaigns={campaigns} customFields={customFields} />
      <div className="grid sm:grid-cols-2 gap-3">
        {([["snapshot", "Snapshot at launch",
           "The audience is frozen when you launch. New contacts joining later do not get this campaign."],
          ["dynamic", "Dynamic while sending",
           "Re-checked while sending: new matches join the queue, people who leave are removed before their turn."]] as const)
          .map(([id, title, text]) =>
          <button key={id} type="button" role="radio"
            aria-checked={audienceMode === id}
            onClick={() => setAudienceMode(id)}
            className={`text-left rounded-2xl border p-4 ${audienceMode === id
              ? "border-[#00B14F] bg-[#E3FAF5]" : "border-[#E5E7EB] bg-white"}`}>
            <div className="font-semibold text-sm">{title}</div>
            <p className="text-xs text-[#555] mt-1">{text}</p>
          </button>)}
      </div>
    </div></div>}
    {step === 1 && <div className="flex-1 min-h-0">
      <EmailBlockEditor businessId={businessId} layout="fill"
        initialDesignJson={initial?.design_json} initialHtml={html}
        subject={subject} onSubjectChange={setSubject}
        onChange={setEditorValue} entityType="campaign" entityId={saved?.id}
        draftKey={initial ? undefined : `campaign:${businessId}`}
        onAutosave={saved ? async value => {
          await saveDraft({ design_json: value.designJson,
            preheader: value.preheader || null,
            body_html: value.bodyHtml, body_text: value.bodyText });
        } : undefined}
        inspectorExtraLabel="Campaign"
        inspectorExtra={<Field label="A/B subject B (optional)"
          hint="Half of recipients get subject B; results show in the report.">
          <input className="input" value={subjectB}
            onChange={e => setSubjectB(e.target.value)}
            placeholder="Alternative subject" /></Field>}
        previewExtra={<EmailPreviewPanel businessId={businessId} subject={subject}
          bodyHtml={html} bodyText={text} purpose="campaign"
          sendingAccountId={accountId || null}
          identityId={sender?.identity_id ?? null}
          note="As the recipient sees it: signature and business footer are added, and the unsubscribe link is added automatically." />}
        purpose="campaign" />
    </div>}


    {step === 2 && <div className="flex-1 min-h-0 overflow-y-auto">
      <div className="max-w-6xl mx-auto w-full px-4 py-5">
        <ScheduleFields businessId={businessId} plan={plan}
          setPlan={setPlan} count={audienceCount} accountId={accountId} />
      </div></div>}

    {step === 3 && <div className="flex-1 min-h-0 overflow-y-auto"><div className="max-w-6xl mx-auto w-full px-4 py-5 space-y-4">
      {review.isError
        ? <div className="card p-8 text-center text-sm text-[#B91C1C]" role="alert">
            Could not run the pre-launch checks.{" "}
            {(review.error as Error)?.message || ""}
            <div className="mt-3 flex justify-center gap-2">
              <button type="button" className="btn-primary text-sm"
                onClick={() => review.refetch()}>Retry checks</button>
              <button type="button" className="btn-ghost text-sm"
                onClick={() => setStep(2)}>Back to Schedule</button>
            </div></div>
        : review.isLoading || !r
        ? <div className="grid lg:grid-cols-2 gap-3" role="status" aria-busy="true" aria-label="Running pre-launch checks">{[0,1,2,3].map(i => <SkeletonBlock key={i} className="h-16 w-full" />)}</div>
        : <>
          <div className="grid lg:grid-cols-2 gap-3">
            {r.items.map(item =>
              <div key={item.key}
                className="flex gap-3 rounded-2xl border border-[#E5E7EB] p-3.5">
                {item.status === "ok"
                  ? <CheckCircle2 size={20} className="text-[#00B14F] shrink-0" />
                  : item.status === "error"
                    ? <XCircle size={20} className="text-[#B91C1C] shrink-0" />
                    : <TriangleAlert size={20} className="text-[#D97706] shrink-0" />}
                <div className="text-sm">
                  <div className="font-semibold">{item.label}
                    {item.blocking && item.status === "error" &&
                      <span className="text-[#B91C1C]"> — must fix</span>}</div>
                  <div className="text-[#555]">{item.detail}</div>
                </div>
              </div>)}
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex-1 min-w-[220px]">
              <Field label="Send a test email">
                <input type="email" className="input" value={testTo}
                  placeholder="you@company.com"
                  onChange={e => setTestTo(e.target.value)} /></Field>
            </div>
            <button className="btn-ghost text-sm" disabled={!testTo || busy}
              onClick={() => testSend.mutate()}>
              {testSend.isPending ? "Sending…" : "Send test"}</button>
            {testMsg && <span className="text-sm text-[#555]">{testMsg}</span>}
          </div>
          {!r.ready && <p className="text-sm text-[#B91C1C]">
            Fix the blocking items above before launching.</p>}
        </>}
    </div></div>}

    {confirming && r && <Modal title="Confirm launch" onClose={() => setConfirming(false)}>
      <div className="space-y-2 text-sm">
        <p>You are about to launch <strong>{name}</strong>:</p>
        <ul className="list-disc pl-5 space-y-1 text-[#333]">
          <li><strong>{num(r.audience_count)} recipients</strong>
            {" "}({audienceMode} audience; {num(r.breakdown.suppressed)} suppressed,{" "}
            {num(r.breakdown.unsubscribed)} unsubscribed,{" "}
            {num(r.breakdown.already_sent)} already-sent and{" "}
            {num(r.breakdown.duplicates_removed + r.breakdown.duplicate_email)}{" "}
            duplicates removed)</li>
          <li>From <strong>{sender ? `${sender.name} <${sender.from_email}>` : "selected identity"}</strong></li>
          <li>Subject: <strong>“{subject}”</strong>
            {subjectB ? ` (A/B with “${subjectB}”)` : ""}</li>
          <li>{plan.send_mode === "paced"
            ? <>Paced at <strong>{num(Number(plan.pace_per_day) || 0)}/day</strong>
              {plan.pace_weekdays_only ? ", weekdays only" : ""}, starting{" "}
              {plan.pace_start_date ? fmtDay(plan.pace_start_date) : "today"}{" "}
              {plan.pace_time} {plan.pace_timezone}
              {Number(plan.pace_spread_hours)
                ? `, spread over ${plan.pace_spread_hours}h` : " (burst)"}
              {(Number(plan.pace_ramp_amount) || Number(plan.pace_ramp_percent))
                ? `, ramping +${plan.pace_ramp_amount || 0}/+${plan.pace_ramp_percent || 0}% per day` : ""}
              {plan.pace_cap ? `, cap ${num(Number(plan.pace_cap))}/day` : ""} —{" "}
              <strong>{r.schedule.sending_days} sending day(s)</strong>,
              finishing <strong>{fmtDay(r.schedule.finish_date)}</strong></>
            : plan.send_mode === "scheduled"
              ? <>Scheduled for <strong>{fmtDate(localInputToIso(plan.scheduled_at))}</strong></>
              : <>Sending <strong>immediately</strong> (account daily cap still applies)</>}</li>
          <li>Suppressed/unsubscribed contacts are rechecked at send time.
            You can pause, edit the pace, or cancel remaining recipients
            after launch.</li>
        </ul>
        <div className="flex justify-end gap-2 pt-3">
          <button className="btn-ghost text-sm" disabled={launch.isPending}
            onClick={() => setConfirming(false)}>
            Not yet</button>
          <button className="btn-primary text-sm flex items-center gap-1"
            disabled={launch.isPending} onClick={() => launch.mutate()}>
            <Rocket size={15} />
            {launch.isPending ? "Launching…" : `Launch to ${num(r.audience_count)} recipients`}
          </button>
        </div>
      </div>
    </Modal>}
  </div>, document.body);
}

/* ---------------- Detail / report ---------------- */
type Report = {
  campaign: Campaign; stats: CampaignStats; progress: CampaignProgress;
  funnel: { stage: string; count: number }[];
  per_day: { date: string; sent: number; delivered: number; opened: number;
    clicked: number; bounced: number }[];
  top_links: { url: string; clicks: number; unique_recipients: number }[];
  devices: { device: string; count: number }[];
  clients: { client: string; count: number }[];
  device_client_available: boolean;
  failures: { email: string; error: string | null }[];
};
type Recipient = { id: string; email: string; name: string; status: string;
  scheduled_for: string; sent_at: string | null; variant: string;
  attempts: number; last_error: string | null; opened_count: number;
  clicked_count: number; first_opened_at: string | null;
  first_clicked_at: string | null; replied_at: string | null };

function ProgressBar({ progress }: { progress: CampaignProgress }) {
  return <div>
    <div className="h-2.5 rounded-full bg-[#E5E7EB] overflow-hidden"
      role="progressbar" aria-valuenow={progress.percent} aria-valuemin={0}
      aria-valuemax={100} aria-label="Campaign progress">
      <div className="h-full bg-[#00B14F] transition-all"
        style={{ width: `${Math.min(100, progress.percent)}%` }} />
    </div>
    <div className="text-xs text-[#555] mt-1 tabular-nums">
      {num(progress.sent)} sent · {num(progress.remaining)} remaining
      {" "}of {num(progress.total)} ({progress.percent}%)
      {progress.next_batch_at && progress.remaining > 0 &&
        <> · next batch {fmtDate(progress.next_batch_at)}</>}
      {progress.eta_finish_at && progress.remaining > 0 &&
        <> · ETA {fmtDate(progress.eta_finish_at)}</>}
    </div>
  </div>;
}

function CampaignDetail({ businessId, campaignId, onBack, actions }: {
  businessId: string; campaignId: string; onBack: () => void;
  actions: (c: Campaign) => React.ReactNode }) {
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const report = useQuery({
    queryKey: ["campaign-report", businessId, campaignId],
    queryFn: () => api.get<Report>(
      `/api/v1/businesses/${businessId}/email/campaigns/${campaignId}/report`),
    refetchInterval: 15000, retry: false,
  });
  const params = new URLSearchParams({ page: String(page), page_size: "25" });
  if (status) params.set("status", status);
  if (search) params.set("search", search);
  const recipients = useQuery({
    queryKey: ["campaign-recipients", businessId, campaignId, page, status, search],
    queryFn: () => api.get<Paginated<Recipient>>(
      `/api/v1/businesses/${businessId}/email/campaigns/${campaignId}/recipients?${params}`),
    retry: false,
  });
  if (report.isLoading)
    return <CardGridSkeleton label="Loading report" />;
  if (report.error || !report.data)
    return <div className="card p-8 text-center text-sm text-[#B91C1C]" role="alert">
      {(report.error as Error)?.message || "Report unavailable"}
      <button className="btn-primary text-sm ml-3"
        onClick={() => report.refetch()}>Retry</button>
      <button className="btn-ghost text-sm ml-2" onClick={onBack}>Back</button></div>;
  const { campaign: c, stats, progress, funnel, per_day } = report.data;
  const maxDay = Math.max(1, ...per_day.map(d => d.sent));
  const maxFunnel = Math.max(1, ...funnel.map(f => f.count));
  const kpis: [string, string][] = [
    ["Audience", num(c.audience_count)],
    ["Sent", `${num(stats.sent)}`],
    ["Open rate", `${stats.open_rate}% (${num(stats.opened)})`],
    ["Click rate", `${stats.click_rate}% (${num(stats.clicked)})`],
    ["Bounce rate", `${stats.bounce_rate}% (${num(stats.bounced)})`],
    ["Unsubscribes", `${num(stats.unsubscribed)} (${stats.unsubscribe_rate}%)`],
    ["Replies", num(stats.replied)],
    ["Failed / skipped", `${num(stats.failed)} / ${num(stats.skipped)}`],
  ];
  return <div className="space-y-4">
    <div className="flex flex-wrap items-center gap-3">
      <button className="btn-ghost text-sm" onClick={onBack}>← Campaigns</button>
      <div className="flex-1 min-w-[220px]">
        <h2 className="text-xl font-semibold">{c.name}</h2>
        <div className="text-sm text-[#555]">{c.subject}
          {c.sender ? ` · ${c.sender.from_name || c.sender.name} <${c.sender.from_email}>` : ""}
          {c.launched_at ? ` · launched ${fmtDate(c.launched_at)}` : ""}</div>
      </div>
      <StatusChip s={c.status} />
      {actions(c)}
    </div>
    <div className="card p-4"><ProgressBar progress={progress} />
      <div className="text-xs text-[#555] mt-2">
        {c.send_mode === "paced"
          ? <>Paced {num(c.pace_per_day || 0)}/day
            {c.pace_weekdays_only ? ", weekdays only" : ""} · {c.pace_time}{" "}
            {c.pace_timezone}
            {progress.pace_cap_today !== null &&
              <> · pace cap today {num(progress.pace_cap_today)}</>}
            {progress.account_cap_today !== null &&
              <> · account cap today {num(progress.account_cap_today)}
                {" "}({num(progress.account_sent_today || 0)} used)</>}
            {" "}· sent today {num(progress.sent_today)}</>
          : c.send_mode === "scheduled"
            ? <>Scheduled for {fmtDate(c.scheduled_at)}</>
            : <>Immediate send</>}
        {" "}· {c.audience_mode} audience
      </div>
    </div>
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
      {kpis.map(([label, value]) =>
        <div key={label} className="card p-4">
          <div className="text-xs font-semibold uppercase tracking-wide text-[#777]">{label}</div>
          <div className="text-xl font-semibold mt-1 tabular-nums">{value}</div>
        </div>)}
    </div>
    <div className="grid lg:grid-cols-2 gap-4">
      <div className="card p-4">
        <h3 className="font-semibold mb-3">Funnel</h3>
        <div className="space-y-2">{funnel.map(f =>
          <div key={f.stage} className="flex items-center gap-3 text-sm">
            <span className="w-24 text-[#555]">{f.stage}</span>
            <div className="flex-1 h-6 rounded-lg bg-[#F0F2F1] overflow-hidden">
              <div className="h-full bg-[#00B14F]"
                style={{ width: `${100 * f.count / maxFunnel}%` }} />
            </div>
            <span className="w-16 text-right tabular-nums font-semibold">{num(f.count)}</span>
          </div>)}</div>
      </div>
      <div className="card p-4">
        <h3 className="font-semibold mb-3">Per day (sent / opened / clicked)</h3>
        {per_day.length === 0
          ? <p className="text-sm text-[#777]">Nothing sent yet.</p>
          : <div className="space-y-2">{per_day.map(d =>
            <div key={d.date} className="text-sm">
              <div className="flex justify-between text-xs text-[#555]">
                <span>{fmtDay(d.date)}</span>
                <span className="tabular-nums">sent {num(d.sent)} · opened {num(d.opened)}
                  {" "}· clicked {num(d.clicked)} · bounced {num(d.bounced)}</span>
              </div>
              <div className="flex gap-1 h-3 mt-0.5" aria-hidden="true">
                <div className="bg-[#00B14F] rounded" style={{ width: `${100 * d.sent / maxDay}%` }} />
              </div>
              <div className="flex gap-1 h-2 mt-0.5" aria-hidden="true">
                <div className="bg-[#2E2E2E] rounded" style={{ width: `${100 * d.opened / maxDay}%` }} />
                <div className="bg-[#F59E0B] rounded" style={{ width: `${100 * d.clicked / maxDay}%` }} />
              </div>
            </div>)}</div>}
      </div>
      <div className="card p-4">
        <h3 className="font-semibold mb-3">Top links</h3>
        {report.data.top_links.length === 0
          ? <p className="text-sm text-[#777]">No clicks recorded yet.</p>
          : <ul className="space-y-2 text-sm">{report.data.top_links.map(l =>
            <li key={l.url} className="flex gap-2">
              <span className="flex-1 truncate text-[#007A38]">{l.url}</span>
              <span className="tabular-nums">{num(l.clicks)} clicks ·{" "}
                {num(l.unique_recipients)} people</span>
            </li>)}</ul>}
      </div>
      <div className="card p-4">
        <h3 className="font-semibold mb-3">Device / email client</h3>
        {!report.data.device_client_available
          ? <p className="text-sm text-[#777]">
              No open/click events yet — device and client appear here once
              recipients engage.</p>
          : <div className="grid grid-cols-2 gap-4 text-sm">
              <ul className="space-y-1">{report.data.devices.map(d =>
                <li key={d.device} className="flex justify-between capitalize">
                  <span>{d.device}</span><span className="tabular-nums">{num(d.count)}</span></li>)}</ul>
              <ul className="space-y-1">{report.data.clients.map(d =>
                <li key={d.client} className="flex justify-between capitalize">
                  <span>{d.client}</span><span className="tabular-nums">{num(d.count)}</span></li>)}</ul>
            </div>}
        {report.data.failures.length > 0 && <>
          <h3 className="font-semibold mt-4 mb-2">Recent failures</h3>
          <ul className="text-[13px] space-y-1">{report.data.failures.slice(0, 8).map(f =>
            <li key={f.email}><span className="font-medium">{f.email}</span>
              <span className="text-[#B91C1C]"> — {f.error || "failed"}</span></li>)}</ul>
          <p className="text-xs text-[#777] mt-1">
            Full failure detail is in Settings → Logs.</p>
        </>}
      </div>
    </div>
    <div className="card p-4">
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <h3 className="font-semibold flex-1">Recipient activity</h3>
        <div className="relative">
          <Search size={15} className="absolute left-3 top-2.5 text-[#777]" />
          <input className="input !pl-9 !w-56" placeholder="Search email or name"
            value={search} aria-label="Search recipients"
            onChange={e => { setSearch(e.target.value); setPage(1); }} />
        </div>
        <select className="input !w-auto" value={status} aria-label="Recipient status"
          onChange={e => { setStatus(e.target.value); setPage(1); }}>
          <option value="">All statuses</option>
          {["pending", "sending", "sent", "delivered", "bounced", "failed",
            "skipped_suppressed", "skipped_status", "cancelled"].map(s =>
            <option key={s} value={s}>{s.replaceAll("_", " ")}</option>)}
        </select>
      </div>
      {recipients.isError
        ? <p className="text-sm text-[#B91C1C]" role="alert">
            Could not load recipients. {(recipients.error as Error)?.message || ""}
            <button className="btn-ghost text-xs ml-2"
              onClick={() => recipients.refetch()}>Retry</button></p>
        : recipients.isLoading
        ? <TableSkeleton rows={4} label="Loading recipients" />
        : !recipients.data?.items.length
          ? <p className="text-sm text-[#777]">No recipients match.</p>
          : <div className="overflow-x-auto"><table className="w-full text-sm">
              <thead><tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
                <th className="py-2 pr-3">Recipient</th><th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Scheduled</th><th className="py-2 pr-3">Sent</th>
                <th className="py-2 pr-3">Opens</th><th className="py-2 pr-3">Clicks</th>
                <th className="py-2">Reply</th></tr></thead>
              <tbody>{recipients.data.items.map(r =>
                <tr key={r.id} className="border-b border-[#F0F2F1]">
                  <td className="py-2 pr-3"><div className="font-medium">{r.name || r.email}</div>
                    <div className="text-xs text-[#777]">{r.email}
                      {r.variant === "B" ? " · variant B" : ""}
                      {r.last_error ? ` · ${r.last_error}` : ""}</div></td>
                  <td className="py-2 pr-3"><StatusChip s={r.status} /></td>
                  <td className="py-2 pr-3 whitespace-nowrap">{fmtDate(r.scheduled_for)}</td>
                  <td className="py-2 pr-3 whitespace-nowrap">{fmtDate(r.sent_at)}</td>
                  <td className="py-2 pr-3 tabular-nums">{r.opened_count}</td>
                  <td className="py-2 pr-3 tabular-nums">{r.clicked_count}</td>
                  <td className="py-2">{r.replied_at ? fmtDate(r.replied_at) : "—"}</td>
                </tr>)}</tbody>
            </table></div>}
      {recipients.data && recipients.data.total > 25 &&
        <div className="flex items-center gap-2 mt-3 text-sm">
          <button className="btn-ghost text-xs" disabled={page <= 1}
            onClick={() => setPage(page - 1)}>Previous</button>
          <span>Page {page} of {Math.ceil(recipients.data.total / 25)}
            {" "}({num(recipients.data.total)} recipients)</span>
          <button className="btn-ghost text-xs"
            disabled={page * 25 >= recipients.data.total}
            onClick={() => setPage(page + 1)}>Next</button>
        </div>}
    </div>
  </div>;
}

/* ---------------- Pace edit (launched campaign) ---------------- */
function PaceEditor({ businessId, campaign, onClose }: {
  businessId: string; campaign: Campaign; onClose: () => void }) {
  const qc = useQueryClient();
  const [plan, setPlan] = useState<Plan>(planFromCampaign(campaign));
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => api.patch(
      `/api/v1/businesses/${businessId}/email/campaigns/${campaign.id}/pace`,
      planPayload(plan)),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] });
      qc.invalidateQueries({ queryKey: ["campaign-report"] }); onClose(); },
    onError: e => setErr(e instanceof Error ? e.message : "Save failed"),
  });
  return <Modal wide title={`Edit pace — ${campaign.name}`} onClose={onClose}>
    <p className="text-sm text-[#555] mb-4">
      {num(campaign.progress.remaining)} recipients remaining. Only unsent
      recipients are rescheduled; what already went out today counts against
      today's cap.</p>
    <ScheduleFields businessId={businessId} plan={plan} setPlan={setPlan}
      count={campaign.progress.remaining}
      accountId={campaign.sending_account_id || ""} />
    {err && <div className="text-sm text-[#B91C1C] mt-3">{err}</div>}
    <div className="flex justify-end gap-2 mt-5">
      <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
      <button className="btn-primary text-sm" disabled={save.isPending}
        onClick={() => save.mutate()}>
        {save.isPending ? "Saving…" : "Save pace"}</button>
    </div>
  </Modal>;
}

/* ---------------- Campaign list ---------------- */
export function CampaignsTab({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [archived, setArchived] = useState(false);
  const params = new URLSearchParams();
  if (search) params.set("search", search);
  if (status) params.set("status", status);
  if (archived) params.set("archived", "true");
  const campaigns = useQuery({
    queryKey: ["email", "campaigns", businessId, search, status, archived],
    queryFn: () => api.get<Campaign[]>(
      `/api/v1/businesses/${businessId}/email/campaigns?${params}`),
    refetchInterval: 20000, retry: false,
  });
  const allCampaigns = useQuery({
    queryKey: ["email", "campaigns-all", businessId],
    queryFn: () => api.get<Campaign[]>(
      `/api/v1/businesses/${businessId}/email/campaigns`),
    retry: false,
  });
  const available = useAvailableIdentities(businessId, "campaign");
  const lists = useQuery({ queryKey: ["lists", businessId],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${businessId}/lists`) });
  const tags = useQuery({ queryKey: ["tags", businessId],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${businessId}/tags`) });
  const segments = useQuery({ queryKey: ["segments", businessId],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${businessId}/segments`) });
  const customFields = useQuery({ queryKey: ["custom-fields", businessId],
    queryFn: () => api.get<CustomField[]>(
      `/api/v1/businesses/${businessId}/custom-fields`) });
  const businesses = useQuery({ queryKey: ["businesses"],
    queryFn: () => api.businesses() });
  const businessTimezone = businesses.data?.find(b => b.id === businessId)
    ?.timezone || "Europe/Budapest";
  const [editing, setEditing] = useState<Campaign | "new" | null>(null);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [paceEditing, setPaceEditing] = useState<Campaign | null>(null);
  const [msg, setMsg] = useState("");
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: string }) =>
      api.post(`/api/v1/businesses/${businessId}/email/campaigns/${id}/${action}`),
    onMutate: ({ id, action }) => setPendingAction(`${id}:${action}`),
    onSettled: () => setPendingAction(null),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] });
      qc.invalidateQueries({ queryKey: ["campaign-report"] }); setMsg(""); },
    onError: e => setMsg(e instanceof Error ? e.message : "Failed"),
  });
  const actBusy = (id: string) =>
    pendingAction !== null && pendingAction.startsWith(`${id}:`);
  const actions = (c: Campaign) => <div className="flex flex-wrap gap-1.5" aria-busy={actBusy(c.id)}>
    {!detailId && <button className="btn-ghost text-sm flex items-center gap-1"
      disabled={actBusy(c.id)} onClick={() => setDetailId(c.id)}><BarChart3 size={15} /> Report</button>}
    {["draft", "scheduled"].includes(c.status) && !c.launched_at && !c.archived &&
      <button className="btn-ghost text-sm" disabled={actBusy(c.id)}
        onClick={() => setEditing(c)}>Edit</button>}
    {["scheduled", "sending"].includes(c.status) && <>
      <button className="btn-ghost text-sm flex items-center gap-1"
        disabled={actBusy(c.id)} onClick={() => act.mutate({ id: c.id, action: "pause" })}>
        <Pause size={15} /> Pause</button>
      <button className="btn-ghost text-sm" disabled={actBusy(c.id)}
        onClick={() => setPaceEditing(c)}>Edit pace</button>
      <button className="btn-ghost text-sm text-[#B91C1C]" disabled={actBusy(c.id)}
        onClick={() => { if (confirm(
          `Cancel remaining ${num(c.progress.remaining)} recipients of "${c.name}"? Already-sent mail stays sent.`))
          act.mutate({ id: c.id, action: "cancel" }); }}>Cancel remaining</button>
    </>}
    {c.status === "paused" && <>
      <button className="btn-primary text-sm flex items-center gap-1"
        disabled={actBusy(c.id)} onClick={() => act.mutate({ id: c.id, action: "resume" })}>
        <Play size={15} /> Resume</button>
      <button className="btn-ghost text-sm" disabled={actBusy(c.id)}
        onClick={() => setPaceEditing(c)}>Edit pace</button>
      <button className="btn-ghost text-sm text-[#B91C1C]" disabled={actBusy(c.id)}
        onClick={() => { if (confirm(
          `Cancel remaining ${num(c.progress.remaining)} recipients of "${c.name}"?`))
          act.mutate({ id: c.id, action: "cancel" }); }}>Cancel remaining</button>
    </>}
    <button className="btn-ghost text-sm flex items-center gap-1"
      disabled={actBusy(c.id)} onClick={() => act.mutate({ id: c.id, action: "duplicate" })}>
      <Copy size={15} /> Duplicate</button>
    {c.archived
      ? <button className="btn-ghost text-sm flex items-center gap-1"
          disabled={actBusy(c.id)} onClick={() => act.mutate({ id: c.id, action: "unarchive" })}>
          <ArchiveRestore size={15} /> Unarchive</button>
      : !["sending"].includes(c.status) &&
        <button className="btn-ghost text-sm flex items-center gap-1"
          disabled={actBusy(c.id)} onClick={() => act.mutate({ id: c.id, action: "archive" })}>
          <Archive size={15} /> Archive</button>}
  </div>;

  if (detailId)
    return <div>
      {msg && <div className="card p-3 mb-3 text-sm text-[#B91C1C]">{msg}</div>}
      <CampaignDetail businessId={businessId} campaignId={detailId}
        onBack={() => setDetailId(null)} actions={actions} />
      {paceEditing && <PaceEditor businessId={businessId} campaign={paceEditing}
        onClose={() => setPaceEditing(null)} />}
    </div>;

  return <div>
    <div className="flex flex-wrap justify-between items-center gap-3 mb-3">
      <p className="text-sm text-[#555]">
        Broadcasts to subscribed contacts only. Suppression is always honored,
        including at send time.</p>
      <button className="btn-primary text-sm flex items-center gap-1"
        onClick={() => setEditing("new")}><Plus size={16} /> New campaign</button>
    </div>
    <div className="flex flex-wrap items-center gap-2 mb-3">
      <div className="relative">
        <Search size={15} className="absolute left-3 top-2.5 text-[#777]" />
        <input className="input !pl-9 !w-64" placeholder="Search campaigns"
          value={search} aria-label="Search campaigns"
          onChange={e => setSearch(e.target.value)} />
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Status filter">
        {["", ...STATUSES].map(s =>
          <button key={s || "all"} type="button" aria-pressed={status === s}
            onClick={() => setStatus(s)}
            className={`px-3 py-1.5 rounded-full text-[13px] font-semibold capitalize ${status === s
              ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
            {s || "All"}</button>)}
      </div>
      <label className="flex items-center gap-2 text-sm ml-auto">
        <input type="checkbox" checked={archived}
          onChange={e => setArchived(e.target.checked)} /> Archived
      </label>
    </div>
    {msg && <div className="card p-3 mb-3 text-sm text-[#B91C1C]">{msg}</div>}
    {campaigns.isLoading
      ? <TableSkeleton label="Loading campaigns" />
      : campaigns.error
        ? <div className="card p-8 text-center text-sm text-[#B91C1C]" role="alert">
            {(campaigns.error as Error).message}
            <button className="btn-primary text-sm ml-3"
              onClick={() => campaigns.refetch()}>Retry</button></div>
        : !campaigns.data?.length
          ? <div className="card p-10 text-center text-sm text-[#555]">
              {search || status || archived
                ? "No campaigns match these filters."
                : "No campaigns yet. Create one, pick an audience, design it, choose a pace, review and launch."}
            </div>
          : <div className="space-y-3">{campaigns.data.map(c =>
            <div key={c.id} className="card p-4">
              <div className="flex flex-wrap gap-3 items-start">
                <div className="flex-1 min-w-[240px]">
                  <button type="button" className="font-semibold text-left hover:underline"
                    onClick={() => setDetailId(c.id)}>{c.name}</button>
                  {c.source === "sample_seed" &&
                    <span className="text-xs text-[#777]"> (sample)</span>}
                  <div className="text-sm text-[#555]">{c.subject || "—"}</div>
                  <div className="text-xs text-[#555] tabular-nums mt-1">
                    Audience {num(c.audience_count)} · sent {num(c.stats.sent)}
                    {" "}· opened {num(c.stats.opened)} ({c.stats.open_rate}%)
                    {" "}· clicked {num(c.stats.clicked)} ({c.stats.click_rate}%)
                    {" "}· bounced {num(c.stats.bounced)} ({c.stats.bounce_rate}%)
                    {" "}· unsubscribed {num(c.stats.unsubscribed)}
                    {c.send_mode === "paced" &&
                      <> · paced {num(c.pace_per_day || 0)}/day
                        {c.pace_weekdays_only ? " weekdays" : ""}</>}
                  </div>
                </div>
                <StatusChip s={c.archived ? "archived" : c.status} />
                {actions(c)}
              </div>
              {(c.progress.total > 0 || c.launched_at) &&
                <div className="mt-3"><ProgressBar progress={c.progress} /></div>}
            </div>)}</div>}
    {editing && <CampaignWizard businessId={businessId}
      initial={editing === "new" ? undefined : editing}
      accounts={toSenderOptions(available.data?.items)}
      lists={lists.data || []} tags={tags.data || []}
      segments={segments.data || []} campaigns={allCampaigns.data || []}
      customFields={customFields.data || []}
      businessTimezone={businessTimezone}
      onClose={() => setEditing(null)}
      onLaunched={c => { setEditing(null); setDetailId(c.id); }} />}
    {paceEditing && <PaceEditor businessId={businessId} campaign={paceEditing}
      onClose={() => setPaceEditing(null)} />}
  </div>;
}
