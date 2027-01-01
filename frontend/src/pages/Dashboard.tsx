import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend,
  Line, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { money, signedMoney } from "../lib/money";
import { AiBriefingCard, AiRejectionCard } from "../components/Ai";

type Period = "7d" | "30d" | "90d" | "365d" | "custom";
const BIZ_COLORS = ["#00B14F", "#2E2E2E", "#3B82F6", "#F59E0B", "#8B5CF6", "#EC4899"];

function periodQs(period: Period, from: string, to: string) {
  if (period === "custom" && from && to)
    return `date_from=${encodeURIComponent(from)}&date_to=${encodeURIComponent(to)}`;
  return `period=${period === "custom" ? "30d" : period}`;
}

function PeriodPicker({ period, setPeriod, from, setFrom, to, setTo }: {
  period: Period; setPeriod: (p: Period) => void;
  from: string; setFrom: (v: string) => void; to: string; setTo: (v: string) => void;
}) {
  return <div className="flex flex-wrap items-center gap-2">
    <div className="flex bg-white border border-[#E5E7EB] rounded-full p-1" role="group"
      aria-label="Date range">
      {(["7d", "30d", "90d", "365d", "custom"] as Period[]).map(p =>
        <button key={p} onClick={() => setPeriod(p)}
          className={`px-3 py-1.5 rounded-full text-sm font-semibold ${
            period === p ? "bg-[#00B14F] text-white" : "text-[#555]"}`}>
          {p === "custom" ? "Custom" : p}</button>)}
    </div>
    {period === "custom" && <>
      <input type="date" aria-label="From date" className="input !w-40" value={from}
        onChange={e => setFrom(e.target.value)} />
      <input type="date" aria-label="To date" className="input !w-40" value={to}
        onChange={e => setTo(e.target.value)} />
    </>}
  </div>;
}

function Kpi({ label, value, note }: { label: string; value: string; note?: string }) {
  return <div className="card p-5">
    <div className="text-sm font-medium text-[#555]">{label}</div>
    <div className="text-[26px] font-semibold tabular-nums mt-1">{value}</div>
    {note && <div className="text-xs text-[#777] mt-1">{note}</div>}
  </div>;
}

function State({ loading, error, empty, children }: {
  loading: boolean; error: unknown; empty?: string; children: React.ReactNode;
}) {
  if (loading) return <div className="py-10 text-center text-sm text-[#777]">Loading…</div>;
  if (error) return <div className="py-10 text-center text-sm text-[#B91C1C]">
    {error instanceof Error ? error.message : "Could not load data."}</div>;
  if (empty) return <div className="py-10 text-center text-sm text-[#777]">{empty}</div>;
  return <>{children}</>;
}

const dateText = (v?: string) => v
  ? new Date(v).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "—";

/* ---------------- Funnel ---------------- */
export function FunnelSection({ period, from, to, compact = false }: {
  period: Period; from: string; to: string; compact?: boolean;
}) {
  const { me, businessId, setBusinessId } = useAuth();
  const nav = useNavigate();
  const [biz, setBiz] = useState("");
  const [pipelineId, setPipelineId] = useState("");
  const funnelBiz = businessId !== "all" ? businessId
    : (biz || me?.memberships[0]?.business_id || "");
  const pipelines = useQuery({
    queryKey: ["pipelines", funnelBiz], enabled: !!funnelBiz,
    queryFn: () => api.get<any[]>(`/api/v1/businesses/${funnelBiz}/pipelines`) });
  const activePipeline = pipelineId || pipelines.data?.find(p => p.is_default)?.id
    || pipelines.data?.[0]?.id || "";
  const qs = periodQs(period, from, to);
  const funnel = useQuery({
    queryKey: ["analytics", "funnel", funnelBiz, activePipeline, qs],
    enabled: !!funnelBiz && !!activePipeline,
    queryFn: () => api.get<any>(
      `/api/v1/businesses/${funnelBiz}/analytics/funnel?pipeline_id=${activePipeline}&${qs}`) });
  const stages: any[] = funnel.data?.stages || [];
  const maxEntered = Math.max(1, ...stages.map(s => s.entered_in_period));
  return <section className="card p-5" aria-label="Pipeline funnel">
    <div className="flex flex-wrap items-center gap-2 mb-1">
      <h2 className="font-semibold flex-1">Pipeline funnel</h2>
      {businessId === "all" && <select aria-label="Funnel business" className="input !w-44"
        value={funnelBiz} onChange={e => { setBiz(e.target.value); setPipelineId(""); }}>
        {me?.memberships.map(m =>
          <option key={m.business_id} value={m.business_id}>{m.business_name}</option>)}
      </select>}
      <select aria-label="Funnel pipeline" className="input !w-48" value={activePipeline}
        onChange={e => setPipelineId(e.target.value)}>
        {pipelines.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
      {!compact && <button className="btn-ghost text-sm" disabled={!activePipeline}
        onClick={() => api.download(
          `/api/v1/businesses/${funnelBiz}/analytics/funnel?pipeline_id=${activePipeline}&${qs}&format=csv`,
          "funnel.csv")}>Export CSV</button>}
    </div>
    <p className="text-xs text-[#777] mb-4">
      Entered in period · conversion to next stage · lost from stage · avg days · MRR in stage.
      Click a stage to open it on the board.</p>
    <State loading={pipelines.isLoading || funnel.isLoading}
      error={pipelines.error || funnel.error}
      empty={!pipelines.isLoading && !pipelines.data?.length
        ? "No pipeline for this business yet." : undefined}>
      <div className="space-y-2">
        {stages.map(s => <button key={s.stage_id}
          onClick={() => {
            setBusinessId(funnelBiz);
            nav(`/pipeline?pipeline_id=${activePipeline}&stage_id=${s.stage_id}`);
          }}
          className="w-full text-left group" aria-label={`Open ${s.stage_name} deals`}>
          <div className="flex flex-wrap items-baseline gap-x-3 text-sm">
            <span className="font-semibold w-32 shrink-0 flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-full shrink-0"
                style={{ background: s.color }} />{s.stage_name}</span>
            <span className="tabular-nums"><b>{s.entered_in_period}</b> entered</span>
            <span className="text-[#555] tabular-nums">{s.current_count} current</span>
            <span className="text-[#555] tabular-nums">
              {s.conversion_to_next_percent === null ? "—"
                : `${s.conversion_to_next_percent}% → next`}</span>
            {s.exited_lost > 0 && <span className="text-[#B91C1C] font-semibold tabular-nums">
              {s.exited_lost} lost</span>}
            <span className="text-[#777] tabular-nums">
              avg {s.avg_days_in_stage === null ? "—" : `${s.avg_days_in_stage}d`}</span>
            <span className="ml-auto font-semibold tabular-nums">
              {money(s.mrr_minor, s.primary_currency)} MRR</span>
          </div>
          <div className="h-3.5 rounded-full bg-[#F0F2F1] mt-1 overflow-hidden">
            <div className="h-full rounded-full transition-all group-hover:opacity-80"
              style={{ width: `${Math.max(2, s.entered_in_period / maxEntered * 100)}%`,
                       background: s.color }} />
          </div>
        </button>)}
        {stages.length > 0 && stages.every(s => s.entered_in_period === 0) &&
          <p className="text-sm text-[#777] text-center py-3">
            No deals entered this pipeline in the selected period.</p>}
      </div>
    </State>
  </section>;
}

/* ---------------- Lost reasons ---------------- */
export function LostReasonsSection({ period, from, to, compact = false }: {
  period: Period; from: string; to: string; compact?: boolean;
}) {
  const { businessId } = useAuth();
  const qs = periodQs(period, from, to);
  const path = businessId === "all"
    ? `/api/v1/analytics/lost-reasons?${qs}`
    : `/api/v1/businesses/${businessId}/analytics/lost-reasons?${qs}`;
  const q = useQuery({ queryKey: ["analytics", "lost", businessId, qs],
    queryFn: () => api.get<any>(path) });
  const rows: any[] = q.data?.by_reason || [];
  const max = Math.max(1, ...rows.map(r => r.count));
  return <section className="card p-5" aria-label="Lost reasons">
    <div className="flex items-center gap-2 mb-1">
      <h2 className="font-semibold flex-1">Why deals are lost</h2>
      {!compact && <button className="btn-ghost text-sm"
        onClick={() => api.download(`${path}&format=csv`, "lost-reasons.csv")}>
        Export CSV</button>}
    </div>
    <p className="text-xs text-[#777] mb-4">
      {q.data ? `${q.data.total_exits} exit(s) in period. ` : ""}
      AI summary of common rejection reasons (OpenRouter, when configured)
      is computed from this exact data — see the AI card on the dashboard.</p>
    <State loading={q.isLoading} error={q.error}
      empty={q.data && q.data.total_exits === 0
        ? "No lost/exited deals in this period." : undefined}>
      <div className="space-y-3">
        {rows.map(r => <div key={`${r.category}-${r.reason_name}-${r.currency}`}>
          <div className="flex flex-wrap gap-x-3 text-sm">
            <span className="font-semibold">{r.reason_name}</span>
            <span className="tabular-nums">{r.count} · {r.percent}%</span>
            <span className="ml-auto text-[#555] tabular-nums">
              lost {money(r.lost_mrr_minor, r.currency)} MRR ·{" "}
              {money(r.lost_one_time_minor, r.currency)} one-time</span>
          </div>
          <div className="h-2.5 rounded-full bg-[#F0F2F1] mt-1 overflow-hidden">
            <div className="h-full rounded-full bg-[#DC2626]"
              style={{ width: `${r.count / max * 100}%` }} />
          </div>
        </div>)}
      </div>
      {!!q.data?.sample_notes?.length && <div className="mt-4 border-t border-[#F0F2F1] pt-3">
        <h3 className="text-sm font-semibold mb-2">Recent exit notes</h3>
        <ul className="space-y-1.5 text-sm text-[#555]">
          {q.data.sample_notes.slice(0, compact ? 3 : 10).map((n: any, i: number) =>
            <li key={i}><b className="text-[#2E2E2E]">{n.reason_name}</b>
              {n.stage_name ? ` from ${n.stage_name}` : ""} — {n.note || n.competitor}
              <span className="text-[#999]"> · {dateText(n.created_at)}</span></li>)}
        </ul></div>}
    </State>
  </section>;
}

/* ---------------- Forecast ---------------- */
export function ForecastSection() {
  const { businessId } = useAuth();
  const path = businessId === "all" ? "/api/v1/analytics/forecast"
    : `/api/v1/businesses/${businessId}/analytics/forecast`;
  const q = useQuery({ queryKey: ["analytics", "forecast", businessId],
    queryFn: () => api.get<any>(path) });
  const rows: any[] = q.data?.by_month || [];
  return <section className="card p-5" aria-label="Forecast">
    <h2 className="font-semibold">Forecast</h2>
    <p className="text-xs text-[#777] mb-3">
      Weighted = value × probability · best = gross pipeline · commit = probability ≥ 70%.</p>
    <State loading={q.isLoading} error={q.error}
      empty={q.data && rows.length === 0 ? "No open deals to forecast." : undefined}>
      <div className="overflow-x-auto"><table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
          {["Close", "Deals", "Gross MRR", "Weighted MRR", "Commit MRR", "Weighted one-time"]
            .map(h => <th key={h} className="py-2 pr-3 font-semibold">{h}</th>)}
        </tr></thead>
        <tbody>{rows.map(r => <tr key={`${r.month}-${r.currency}`}
          className="border-b border-[#F0F2F1]">
          <td className="py-2 pr-3 font-semibold">{r.label}</td>
          <td className="py-2 pr-3 tabular-nums">{r.deal_count}</td>
          <td className="py-2 pr-3 tabular-nums">{money(r.gross_mrr_minor, r.currency)}</td>
          <td className="py-2 pr-3 tabular-nums font-semibold">
            {money(r.weighted_mrr_minor, r.currency)}</td>
          <td className="py-2 pr-3 tabular-nums">{money(r.commit_mrr_minor, r.currency)}</td>
          <td className="py-2 pr-3 tabular-nums">
            {money(r.weighted_one_time_minor, r.currency)}</td>
        </tr>)}</tbody>
      </table></div>
    </State>
  </section>;
}


/* ---------------- Finance analytics (ledger-backed graphs) ---------------- */
type FinanceSeriesPoint = { month: string; currency: string;
  income_minor: number; expenses_minor: number; net_minor: number };
type FinanceCategoryRow = { category: string; currency: string; amount_minor: number };
type FinanceBusinessRow = { business_id: string; business_name?: string;
  currency: string; income_minor: number; expenses_minor: number; net_minor: number };
type FinanceAccountRow = { account: string; currency: string;
  income_minor: number; expenses_minor: number; net_minor: number };
type FinanceAnalyticsData = {
  finance_series?: FinanceSeriesPoint[] | null;
  finance_by_category?: { income?: FinanceCategoryRow[]; expense?: FinanceCategoryRow[] } | null;
  finance_by_business?: FinanceBusinessRow[] | null;
  finance_by_account?: FinanceAccountRow[] | null;
  finance_currencies?: string[] | null;
  finance_access?: boolean;
};
const CHART_COLORS = ["#00B14F", "#2E2E2E", "#7ED3B2", "#F59E0B", "#8B5CF6", "#3B82F6"];
const monthLabel = (month: string) => {
  const [y, m] = month.split("-").map(Number);
  return y && m ? new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString("en-GB",
    { month: "short", year: "2-digit", timeZone: "UTC" }) : month;
};
const compactMoney = (major: number, currency: string) =>
  new Intl.NumberFormat(currency === "HUF" ? "hu-HU" : "en-IE", {
    style: "currency", currency, notation: "compact", maximumFractionDigits: 1,
  }).format(major);

export function FinanceAnalyticsSection({ data, primaryCurrency }: {
  data: FinanceAnalyticsData; primaryCurrency: string }) {
  const series = data.finance_series;
  const [currencyChoice, setCurrencyChoice] = useState("");
  const [months, setMonths] = useState<6 | 12 | 24>(12);
  const currencies = useMemo(() => {
    const found = new Set<string>(data.finance_currencies || []);
    (series || []).forEach(r => found.add(r.currency));
    (data.finance_by_business || []).forEach(r => found.add(r.currency));
    return [...found];
  }, [data, series]);
  /* Finance figures are redacted without finance.view: no series, no graphs. */
  if (!series || data.finance_access === false) return null;
  const currency = currencies.includes(currencyChoice) ? currencyChoice
    : currencies.includes(primaryCurrency) ? primaryCurrency
    : currencies[0] || primaryCurrency;

  const inCurrency = [...series].filter(r => r.currency === currency)
    .sort((a, b) => a.month.localeCompare(b.month));
  const latest = inCurrency[inCurrency.length - 1]?.month;
  const cutoff = latest ? (() => {
    const [y, m] = latest.split("-").map(Number);
    const d = new Date(Date.UTC(y, m - months, 1));
    return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
  })() : "";
  const chartData = inCurrency.filter(r => r.month >= cutoff).map(r => ({
    month: monthLabel(r.month),
    Income: r.income_minor / 100,
    Expenses: Math.abs(r.expenses_minor) / 100,
    Net: r.net_minor / 100,
  }));
  const totals = inCurrency.filter(r => r.month >= cutoff).reduce(
    (acc, r) => ({ income: acc.income + r.income_minor,
      expenses: acc.expenses + Math.abs(r.expenses_minor),
      net: acc.net + r.net_minor }), { income: 0, expenses: 0, net: 0 });

  const categoryRows = (kind: "income" | "expense") =>
    (data.finance_by_category?.[kind] || [])
      .filter(r => r.currency === currency && r.amount_minor !== 0)
      .map(r => ({ name: r.category || "Uncategorized",
        value: Math.abs(r.amount_minor) / 100, minor: Math.abs(r.amount_minor) }))
      .sort((a, b) => b.value - a.value);
  const expenseCats = categoryRows("expense");
  const expenseDonut = expenseCats.length > 7
    ? [...expenseCats.slice(0, 7),
       { name: "Other", minor: expenseCats.slice(7).reduce((n, r) => n + r.minor, 0),
         value: expenseCats.slice(7).reduce((n, r) => n + r.value, 0) }]
    : expenseCats;
  const incomeCats = categoryRows("income").slice(0, 8);
  const byBusiness = (data.finance_by_business || [])
    .filter(r => r.currency === currency);
  const byAccount = (data.finance_by_account || [])
    .filter(r => r.currency === currency && r.account);
  const tooltipMoney = (value: number | string, name: string) =>
    [signedMoney(Math.round(Number(value) * 100), currency), name] as [string, string];

  return <section className="space-y-4" aria-label="Finance graphs">
    <div className="flex flex-wrap items-end gap-3">
      <div className="flex-1 min-w-[220px]">
        <h2 className="text-lg font-semibold">Income vs expenses</h2>
        <p className="text-xs text-[#777]">
          From the finance ledger. The timeline selector filters this monthly
          chart; the period picker at the top still controls the KPI cards.
          Amounts are shown per currency — never converted.</p>
      </div>
      <label className="text-sm">Currency{" "}
        <select aria-label="Finance graph currency" className="input !w-28 !h-9"
          value={currency} onChange={e => setCurrencyChoice(e.target.value)}>
          {(currencies.length ? currencies : [currency]).map(c =>
            <option key={c} value={c}>{c}</option>)}
        </select></label>
      <div className="flex bg-white border border-[#E5E7EB] rounded-full p-1"
        role="group" aria-label="Finance timeline">
        {([6, 12, 24] as const).map(n =>
          <button key={n} onClick={() => setMonths(n)}
            className={`px-3 py-1.5 rounded-full text-sm font-semibold ${
              months === n ? "bg-[#00B14F] text-white" : "text-[#555]"}`}>
            {n} mo</button>)}
      </div>
    </div>

    <div className="card p-5">
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm tabular-nums mb-2">
        <span>Income <b className="text-[#007A38]">
          {signedMoney(totals.income, currency)}</b></span>
        <span>Expenses <b className="text-[#B91C1C]">
          {signedMoney(-totals.expenses, currency)}</b></span>
        <span>Net <b className={totals.net < 0 ? "text-[#B91C1C]" : "text-[#007A38]"}>
          {signedMoney(totals.net, currency)}</b></span>
        <span className="text-[#777]">last {months} months ({currency})</span>
      </div>
      {chartData.length === 0
        ? <p className="text-sm text-[#777] py-10 text-center">
            No ledger entries in {currency} yet. Add or import entries in Finance → Ledger.</p>
        : <div className="h-72"><ResponsiveContainer>
            <ComposedChart data={chartData}>
              <CartesianGrid stroke="#E5E7EB" vertical={false} />
              <XAxis dataKey="month" fontSize={12} />
              <YAxis fontSize={12} tickFormatter={(v: number) => compactMoney(v, currency)} />
              <Tooltip formatter={tooltipMoney} />
              <Legend />
              <Bar dataKey="Income" fill="#00B14F" radius={[4, 4, 0, 0]} />
              <Bar dataKey="Expenses" fill="#DC2626" radius={[4, 4, 0, 0]} />
              <Line type="monotone" dataKey="Net" stroke="#2E2E2E" strokeWidth={2.5}
                dot={{ r: 3 }} />
            </ComposedChart></ResponsiveContainer></div>}
    </div>

    <div className="grid lg:grid-cols-2 gap-4">
      <section className="card p-5" aria-label="Expenses by category">
        <h3 className="font-semibold">Expenses by category ({currency})</h3>
        {expenseDonut.length === 0
          ? <p className="text-sm text-[#777] py-8 text-center">
              No categorized expenses in {currency}.</p>
          : <div className="flex flex-wrap items-center gap-4">
              <div className="h-52 w-52 shrink-0"><ResponsiveContainer>
                <PieChart>
                  <Pie data={expenseDonut} dataKey="value" nameKey="name"
                    innerRadius={55} outerRadius={82} paddingAngle={2}>
                    {expenseDonut.map((row, i) =>
                      <Cell key={row.name} fill={CHART_COLORS[i % CHART_COLORS.length]} />)}
                  </Pie>
                  <Tooltip formatter={tooltipMoney} />
                </PieChart></ResponsiveContainer></div>
              <ul className="flex-1 min-w-[180px] space-y-1.5">
                {expenseDonut.map((row, i) =>
                  <li key={row.name} className="flex items-center gap-2 text-sm">
                    <span className="w-2.5 h-2.5 rounded-full shrink-0"
                      style={{ background: CHART_COLORS[i % CHART_COLORS.length] }} />
                    <span className="flex-1 truncate">{row.name}</span>
                    <span className="font-semibold tabular-nums">
                      {money(row.minor, currency)}</span></li>)}
              </ul>
            </div>}
      </section>
      <section className="card p-5" aria-label="Income by category">
        <h3 className="font-semibold">Income by category ({currency})</h3>
        {incomeCats.length === 0
          ? <p className="text-sm text-[#777] py-8 text-center">
              No categorized income in {currency}.</p>
          : <div className="h-60 mt-2"><ResponsiveContainer>
              <BarChart data={incomeCats} layout="vertical"
                margin={{ left: 24, right: 16 }}>
                <CartesianGrid stroke="#E5E7EB" horizontal={false} />
                <XAxis type="number" fontSize={12}
                  tickFormatter={(v: number) => compactMoney(v, currency)} />
                <YAxis type="category" dataKey="name" fontSize={12} width={110} />
                <Tooltip formatter={tooltipMoney} />
                <Bar dataKey="value" name="Income" fill="#00B14F"
                  radius={[0, 4, 4, 0]} />
              </BarChart></ResponsiveContainer></div>}
      </section>
    </div>

    {(byBusiness.length > 0 || byAccount.length > 0) &&
      <div className="grid lg:grid-cols-2 gap-4">
        {byBusiness.length > 0 && <section className="card p-5"
          aria-label="Finance by business">
          <h3 className="font-semibold mb-3">By business ({currency})</h3>
          {byBusiness.length > 1 && <div className="h-48 mb-3"><ResponsiveContainer>
            <BarChart data={byBusiness.map(r => ({
              name: r.business_name || r.business_id,
              Income: r.income_minor / 100,
              Expenses: Math.abs(r.expenses_minor) / 100,
              Net: r.net_minor / 100 }))}>
              <CartesianGrid stroke="#E5E7EB" vertical={false} />
              <XAxis dataKey="name" fontSize={12} />
              <YAxis fontSize={12}
                tickFormatter={(v: number) => compactMoney(v, currency)} />
              <Tooltip formatter={tooltipMoney} /><Legend />
              <Bar dataKey="Income" fill="#00B14F" radius={[4, 4, 0, 0]} />
              <Bar dataKey="Expenses" fill="#DC2626" radius={[4, 4, 0, 0]} />
              <Bar dataKey="Net" fill="#2E2E2E" radius={[4, 4, 0, 0]} />
            </BarChart></ResponsiveContainer></div>}
          <div className="overflow-x-auto"><table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-[#777]">
              <th className="py-2 pr-3">Business</th>
              <th className="py-2 pr-3 text-right">Income</th>
              <th className="py-2 pr-3 text-right">Expenses</th>
              <th className="py-2 text-right">Net</th></tr></thead>
            <tbody>{byBusiness.map(r =>
              <tr key={`${r.business_id}-${r.currency}`}
                className="border-t border-[#F0F2F1]">
                <td className="py-2 pr-3 font-medium">{r.business_name || r.business_id}</td>
                <td className="py-2 pr-3 text-right tabular-nums text-[#007A38]">
                  {signedMoney(r.income_minor, currency)}</td>
                <td className="py-2 pr-3 text-right tabular-nums text-[#B91C1C]">
                  {signedMoney(-Math.abs(r.expenses_minor), currency)}</td>
                <td className={`py-2 text-right tabular-nums font-semibold ${
                  r.net_minor < 0 ? "text-[#B91C1C]" : "text-[#007A38]"}`}>
                  {signedMoney(r.net_minor, currency)}</td>
              </tr>)}</tbody>
          </table></div>
        </section>}
        {byAccount.length > 0 && <section className="card p-5"
          aria-label="Finance by account">
          <h3 className="font-semibold mb-3">By account / source ({currency})</h3>
          <div className="overflow-x-auto"><table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-[#777]">
              <th className="py-2 pr-3">Account</th>
              <th className="py-2 pr-3 text-right">Income</th>
              <th className="py-2 pr-3 text-right">Expenses</th>
              <th className="py-2 text-right">Net</th></tr></thead>
            <tbody>{byAccount.map(r =>
              <tr key={`${r.account}-${r.currency}`}
                className="border-t border-[#F0F2F1]">
                <td className="py-2 pr-3 font-medium">{r.account}</td>
                <td className="py-2 pr-3 text-right tabular-nums text-[#007A38]">
                  {signedMoney(r.income_minor, currency)}</td>
                <td className="py-2 pr-3 text-right tabular-nums text-[#B91C1C]">
                  {signedMoney(-Math.abs(r.expenses_minor), currency)}</td>
                <td className={`py-2 text-right tabular-nums font-semibold ${
                  r.net_minor < 0 ? "text-[#B91C1C]" : "text-[#007A38]"}`}>
                  {signedMoney(r.net_minor, currency)}</td>
              </tr>)}</tbody>
          </table></div>
        </section>}
      </div>}
  </section>;
}

/* ---------------- Dashboard ---------------- */
export default function Dashboard() {
  const { me, businessId } = useAuth();
  const navigate = useNavigate();
  const [period, setPeriod] = useState<Period>("30d");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const qs = periodQs(period, from, to);
  const path = businessId === "all" ? `/api/v1/analytics/dashboard?${qs}`
    : `/api/v1/businesses/${businessId}/analytics/dashboard?${qs}`;
  const q = useQuery({ queryKey: ["analytics", "dashboard", businessId, qs],
    queryFn: () => api.get<any>(path) });
  const d = q.data;
  const cur = d?.primary_currency || "EUR";
  const current = businessId === "all" ? "All Businesses"
    : me?.memberships.find(m => m.business_id === businessId)?.business_name || "";
  const businesses = useMemo(() => {
    const ids = new Set<string>();
    (d?.revenue_series_12m || []).forEach((row: any) =>
      Object.keys(row.values).forEach(id => ids.add(id)));
    return [...ids].map(id => ({
      id, name: me?.memberships.find(m => m.business_id === id)?.business_name
        || d?.revenue_by_business?.find((r: any) => r.business_id === id)?.business_name
        || id }));
  }, [d, me]);
  const series = (d?.revenue_series_12m || []).map((row: any) => ({
    month: row.month.slice(2),
    ...Object.fromEntries(businesses.map(b => [b.name, (row.values[b.id] || 0) / 100])) }));
  const donut = (d?.revenue_by_business || [])
    .filter((r: any) => r.currency === cur && r.amount_minor > 0)
    .map((r: any) => ({ name: r.business_name, value: r.amount_minor / 100 }));
  const delta = d?.collected_delta_percent;
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end gap-3">
      <div className="flex-1 min-w-[220px]">
        <h1 className="text-[26px] font-semibold">Agency Dashboard</h1>
        <p className="text-sm text-[#555]">Welcome back, {me?.user.name} — {current}.
          {d?.sample_data_present ? " Numbers include labeled sample data." : ""}
          {d && !d.finance_access ? " Finance figures hidden (no finance permission)." : ""}</p>
      </div>
      <PeriodPicker period={period} setPeriod={setPeriod} from={from} setFrom={setFrom}
        to={to} setTo={setTo} />
    </div>
    <State loading={q.isLoading} error={q.error}>
      {d && <>
        <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
          <Kpi label="Collected revenue" value={money(d.collected_minor, cur)}
            note={delta === null || delta === undefined
              ? `Previous period ${money(d.collected_prev_minor, cur)}`
              : `${delta >= 0 ? "▲" : "▼"} ${Math.abs(delta)}% vs previous period`} />
          <Kpi label="MRR / ARR" value={money(d.mrr_minor, cur)}
            note={`ARR ${money(d.arr_minor, cur)} · ${d.kpis.active_subscriptions} active subs`} />
          <Kpi label="Profit" value={money(d.profit_minor, cur)}
            note={`Expenses ${money(d.expenses_minor, cur)} · one-time ${money(d.one_time_collected_minor, cur)}`} />
          <Kpi label="Outstanding" value={money(d.outstanding_minor, cur)}
            note={d.overdue_minor ? `${money(d.overdue_minor, cur)} overdue` : "Nothing overdue"} />
          <Kpi label="Active customers" value={String(d.kpis.active_customers)}
            note={`${d.kpis.trial_subscriptions} trials · churn ${d.kpis.churn_rate_percent}%`} />
          <Kpi label="Open pipeline" value={`${money(d.open_pipeline_mrr_minor, cur)} MRR`}
            note={`${d.kpis.open_deals} deals · weighted ${money(d.weighted_mrr_minor, cur)} MRR`} />
          <Kpi label="Win rate" value={d.kpis.win_rate_percent === null
              ? "—" : `${d.kpis.win_rate_percent}%`}
            note={`${d.kpis.won_in_period} won · ${d.kpis.lost_in_period} lost in period`} />
          <Kpi label="New leads" value={String(d.kpis.new_leads_in_period)}
            note={`${d.kpis.trials_ending_14d} trials ending ≤14d · ${d.kpis.tasks_open ?? 0} open tasks`} />
        </div>

        {!!d.alerts.length && <section className="card p-5 !bg-[#FFF7ED] !border-[#FDBA74]"
          aria-label="Needs attention">
          <h2 className="font-semibold mb-2">Needs attention</h2>
          <ul className="flex flex-wrap gap-2">
            {d.alerts.map((a: any) => <li key={a.kind}
              className="bg-white border border-[#FDBA74] rounded-full px-3 py-1 text-sm font-medium">
              {a.title}</li>)}
          </ul></section>}

        <div className="grid lg:grid-cols-3 gap-4">
          <section className="card p-5 lg:col-span-2">
            <h2 className="font-semibold">Collected revenue by business</h2>
            <p className="text-xs text-[#777]">Last 12 months from real payments ({cur}),
              net of refunds.</p>
            <div className="h-64 mt-3"><ResponsiveContainer>
              <AreaChart data={series}>
                <CartesianGrid stroke="#E5E7EB" vertical={false} />
                <XAxis dataKey="month" fontSize={12} /><YAxis fontSize={12} />
                <Tooltip formatter={(value: any, name: any) =>
                  [money(Math.round(Number(value) * 100), cur), name]} />
                {businesses.map((b, i) => <Area key={b.id} type="monotone"
                  dataKey={b.name} stackId="1" stroke={BIZ_COLORS[i % BIZ_COLORS.length]}
                  fill={BIZ_COLORS[i % BIZ_COLORS.length]} fillOpacity={0.25}
                  strokeWidth={2} />)}
              </AreaChart></ResponsiveContainer></div>
          </section>
          <section className="card p-5">
            <h2 className="font-semibold">Revenue share (period)</h2>
            {donut.length === 0
              ? <p className="text-sm text-[#777] mt-6 text-center">
                  No collected revenue in this period.</p>
              : <div className="h-52"><ResponsiveContainer>
                  <PieChart>
                    <Pie data={donut} dataKey="value" nameKey="name" innerRadius={55}
                      outerRadius={80} paddingAngle={2}>
                      {donut.map((_: any, i: number) =>
                        <Cell key={i} fill={BIZ_COLORS[i % BIZ_COLORS.length]} />)}
                    </Pie>
                    <Tooltip formatter={(value: any, name: any) =>
                      [money(Math.round(Number(value) * 100), cur), name]} />
                  </PieChart></ResponsiveContainer></div>}
            <ul className="space-y-1.5 mt-2">
              {(d.revenue_by_business || []).map((r: any) =>
                <li key={`${r.business_id}-${r.currency}`}
                  className="flex justify-between text-sm">
                  <span>{r.business_name}</span>
                  <span className="font-semibold tabular-nums">
                    {money(r.amount_minor, r.currency)} · MRR {money(r.mrr_minor, r.currency)}
                  </span></li>)}
            </ul>
          </section>
        </div>

        <FinanceAnalyticsSection data={d} primaryCurrency={cur} />

        <FunnelSection period={period} from={from} to={to} compact />
        <div className="grid lg:grid-cols-2 gap-4">
          <LostReasonsSection period={period} from={from} to={to} compact />
          <ForecastSection />
        </div>

        <div className="grid lg:grid-cols-3 gap-4">
          <section className="card p-5">
            <h2 className="font-semibold mb-3">Top customers (LTV)</h2>
            {d.top_customers.length === 0
              ? <p className="text-sm text-[#777]">No payments yet.</p>
              : <ul className="space-y-2">{d.top_customers.slice(0, 8).map((c: any) =>
                  <li key={`${c.contact_business_id}-${c.currency}`}
                    className="flex justify-between gap-2 text-sm">
                    <span className="truncate">{c.contact_name || c.company_name || "—"}
                      {c.company_name && c.contact_name
                        ? <span className="text-[#777]"> · {c.company_name}</span> : ""}</span>
                    <span className="font-semibold tabular-nums shrink-0">
                      {money(c.ltv_minor, c.currency)}</span></li>)}</ul>}
            {!!d.revenue_by_person.length && <>
              <h3 className="text-sm font-semibold mt-4 mb-2">Revenue per salesperson</h3>
              <ul className="space-y-1.5">{d.revenue_by_person.map((r: any) =>
                <li key={`${r.user_id}-${r.currency}`} className="flex justify-between text-sm">
                  <span>{r.name}</span>
                  <span className="font-semibold tabular-nums">
                    {money(r.amount_minor, r.currency)}</span></li>)}</ul></>}
          </section>
          <section className="card p-5">
            <h2 className="font-semibold mb-3">Upcoming</h2>
            {d.upcoming.length === 0
              ? <p className="text-sm text-[#777]">Nothing due soon.</p>
              : <ul className="space-y-2">{d.upcoming.slice(0, 8).map((u: any, i: number) =>
                  <li key={i} className="flex justify-between gap-2 text-sm">
                    <span className={u.overdue ? "text-[#B91C1C] font-medium" : ""}>
                      {u.title}</span>
                    <span className="text-[#777] shrink-0 tabular-nums">
                      {dateText(u.date)}</span></li>)}</ul>}
          </section>
          <div className="space-y-4">
            <section className="card p-5">
              <h2 className="font-semibold mb-3">Recent activity</h2>
              {d.recent_activity.length === 0
                ? <p className="text-sm text-[#777]">No activity yet.</p>
                : <ul className="space-y-1.5">{d.recent_activity.slice(0, 8).map(
                    (a: any, i: number) => <li key={i} className="text-sm flex gap-2">
                      <span className="flex-1 truncate">{a.title}</span>
                      <span className="text-[#999] shrink-0">{dateText(a.created_at)}</span>
                    </li>)}</ul>}
            </section>
            <section className="card p-5">
              <div className="flex items-center justify-between mb-3">
                <h2 className="font-semibold">Tasks</h2>
                <button className="text-sm font-semibold text-[#007A38]"
                  onClick={() => navigate("/projects")}>Open projects</button>
              </div>
              <div className="flex gap-2 text-xs font-semibold mb-3">
                <span className="bg-[#E3FAF5] text-[#007A38] rounded-full px-2.5 py-1">
                  {d.kpis.tasks_due ?? 0} due ≤7d</span>
                <span className="bg-[#FEE2E2] text-[#B91C1C] rounded-full px-2.5 py-1">
                  {d.kpis.tasks_overdue ?? 0} overdue</span>
                <span className="bg-[#F0F2F1] rounded-full px-2.5 py-1">
                  {d.kpis.tasks_open ?? 0} open</span>
              </div>
              {!(d.tasks || []).length
                ? <p className="text-sm text-[#777]">No open tasks.</p>
                : <ul className="space-y-2">{d.tasks.slice(0, 6).map((t: any) =>
                    <li key={t.id} className="flex justify-between gap-2 text-sm">
                      <span className={t.overdue ? "text-[#B91C1C] font-medium" : ""}>
                        {t.title}{t.mine ? " · mine" : ""}</span>
                      <span className="text-[#777] shrink-0 tabular-nums">
                        {t.due_at ? dateText(t.due_at) : "—"}</span></li>)}</ul>}
            </section>
            <AiBriefingCard />
            <AiRejectionCard />
          </div>
        </div>
      </>}
    </State>
  </div>;
}

/* ---------------- Reports ---------------- */
export function ReportsPage() {
  const { businessId } = useAuth();
  const [period, setPeriod] = useState<Period>("90d");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const qs = periodQs(period, from, to);
  const path = businessId === "all" ? `/api/v1/analytics/dashboard?${qs}`
    : `/api/v1/businesses/${businessId}/analytics/dashboard?${qs}`;
  const q = useQuery({ queryKey: ["analytics", "dashboard", businessId, qs],
    queryFn: () => api.get<any>(path) });
  const d = q.data;
  return <div className="space-y-4">
    <div className="flex flex-wrap items-end gap-3">
      <div className="flex-1 min-w-[220px]">
        <h1 className="text-[26px] font-semibold">Reports</h1>
        <p className="text-sm text-[#555]">
          Funnel, lost-reason and revenue reports from real CRM history.</p>
      </div>
      <PeriodPicker period={period} setPeriod={setPeriod} from={from} setFrom={setFrom}
        to={to} setTo={setTo} />
    </div>
    <FunnelSection period={period} from={from} to={to} />
    <LostReasonsSection period={period} from={from} to={to} />
    <AiRejectionCard period={period === "custom" ? "90d" : period} />
    <ForecastSection />
    <section className="card p-5">
      <h2 className="font-semibold mb-3">Revenue reports</h2>
      <State loading={q.isLoading} error={q.error}>
        {d && <div className="grid md:grid-cols-3 gap-6">
          {([["By business", d.revenue_by_business.map((r: any) => [
              r.business_name, money(r.amount_minor, r.currency),
              `MRR ${money(r.mrr_minor, r.currency)}`])],
            ["By salesperson", d.revenue_by_person.map((r: any) => [
              r.name, money(r.amount_minor, r.currency), ""])],
            ["By product (all time)", d.revenue_by_product_all_time.map((r: any) => [
              r.name, money(r.amount_minor, r.currency), ""])]] as const)
            .map(([title, rows]) => <div key={title}>
              <h3 className="text-sm font-semibold mb-2">{title}</h3>
              {rows.length === 0
                ? <p className="text-sm text-[#777]">No collected revenue yet.</p>
                : <ul className="space-y-1.5">{rows.map((row: any, i: number) =>
                    <li key={i} className="flex justify-between gap-2 text-sm">
                      <span className="truncate">{row[0]}</span>
                      <span className="font-semibold tabular-nums shrink-0">
                        {row[1]}{row[2] ? <span className="text-[#777] font-normal">
                          {" "}· {row[2]}</span> : ""}</span></li>)}</ul>}
            </div>)}
        </div>}
      </State>
    </section>
  </div>;
}
