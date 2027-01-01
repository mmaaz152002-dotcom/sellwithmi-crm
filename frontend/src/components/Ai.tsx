import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Send, Sparkles, X } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

export function useAiBusiness() {
  const { me, businessId } = useAuth();
  const [picked, setPicked] = useState("");
  const id = businessId !== "all" ? businessId
    : picked || me?.memberships[0]?.business_id || "";
  return { id, picked, setPicked, memberships: me?.memberships ?? [],
           isAll: businessId === "all" };
}

function BizPicker({ value, onChange, memberships }: any) {
  if (!memberships || memberships.length < 2) return null;
  return <select className="input !w-auto !h-9 text-sm" value={value}
    aria-label="AI business" onChange={e => onChange(e.target.value)}>
    {memberships.map((m: any) =>
      <option key={m.business_id} value={m.business_id}>{m.business_name}</option>)}
  </select>;
}

const errText = (e: unknown) => e instanceof Error ? e.message : "AI request failed";

export function AiBriefingCard() {
  const { id, setPicked, memberships, isAll } = useAiBusiness();
  const qc = useQueryClient();
  const cached = useQuery({ queryKey: ["ai-briefing", id], enabled: !!id,
    retry: false,
    queryFn: () => api.get<any>(`/api/v1/businesses/${id}/ai/daily-briefing/cached`) });
  const gen = useMutation({
    mutationFn: () => api.post<any>(`/api/v1/businesses/${id}/ai/daily-briefing`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ai-briefing", id] }) });
  const d = gen.data || (cached.data && !cached.data.empty ? cached.data : null);
  return <section className="rounded-[20px] border border-[#E5E7EB] bg-[#E3FAF5] p-5">
    <div className="flex items-center gap-2 flex-wrap">
      <Sparkles size={17} className="text-[#007A38]" />
      <h2 className="font-semibold flex-1">AI Briefing</h2>
      {isAll && <BizPicker value={id} onChange={setPicked} memberships={memberships} />}
      <button className="btn-ghost !px-3 text-sm" disabled={!id || gen.isPending}
        onClick={() => gen.mutate()}>
        <RefreshCw size={14} className="inline mr-1" />{gen.isPending ? "Generating…" : "Generate"}</button>
    </div>
    {gen.isError
      ? <p className="text-sm text-[#92400E] mt-2">{errText(gen.error)}</p>
      : d ? <div className="mt-2 text-sm">
          <p className="font-semibold">{d.headline}</p>
          <ul className="list-disc ml-5 mt-1 space-y-0.5">
            {(d.bullets || []).map((b: string, i: number) => <li key={i}>{b}</li>)}</ul>
          {(d.priorities || []).length > 0 && <>
            <p className="font-semibold mt-2">Priorities</p>
            <ul className="list-disc ml-5 space-y-0.5">
              {d.priorities.map((b: string, i: number) => <li key={i}>{b}</li>)}</ul></>}
        </div>
      : <p className="text-sm text-[#555] mt-1">
          {cached.data?.configured === false
            ? "AI not configured — set OPENROUTER_API_KEY in backend .env."
            : "Generate a briefing from today's real CRM numbers."}</p>}
  </section>;
}

export function AiRejectionCard({ period = "90d" }: { period?: string }) {
  const { id, setPicked, memberships, isAll } = useAiBusiness();
  const qc = useQueryClient();
  const cached = useQuery({ queryKey: ["ai-rejection", id], enabled: !!id,
    retry: false,
    queryFn: () => api.get<any>(`/api/v1/businesses/${id}/ai/rejection-summary/cached`) });
  const gen = useMutation({
    mutationFn: (force: boolean) => api.post<any>(
      `/api/v1/businesses/${id}/ai/rejection-summary?period=${period}&force=${force}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ai-rejection", id] }) });
  const d = gen.data || (cached.data && !cached.data.empty ? cached.data : null);
  return <section className="card p-5" aria-label="AI rejection summary">
    <div className="flex items-center gap-2 flex-wrap">
      <Sparkles size={17} className="text-[#007A38]" />
      <h2 className="font-semibold flex-1">AI rejection summary</h2>
      {isAll && <BizPicker value={id} onChange={setPicked} memberships={memberships} />}
      <button className="btn-ghost !px-3 text-sm" disabled={!id || gen.isPending}
        onClick={() => gen.mutate(!!d)}>
        <RefreshCw size={14} className="inline mr-1" />
        {gen.isPending ? "Generating…" : d ? "Regenerate" : "Generate"}</button>
    </div>
    {gen.isError
      ? <p className="text-sm text-[#92400E] mt-2">{errText(gen.error)}</p>
      : d ? <div className="mt-2 text-sm">
          <p className="font-semibold">{d.headline}</p>
          <ul className="mt-2 space-y-1.5">{(d.themes || []).map((t: any, i: number) =>
            <li key={i}><span className="font-semibold">{t.reason_name}</span>{" "}
              <span className="tabular-nums">{t.count} ({t.percent}%)</span>
              {t.insight && <span className="text-[#555]"> — {t.insight}</span>}</li>)}</ul>
          {(d.recommendations || []).length > 0 && <>
            <p className="font-semibold mt-3">Suggested fixes</p>
            <ul className="list-disc ml-5 space-y-0.5">
              {d.recommendations.map((r: string, i: number) => <li key={i}>{r}</li>)}</ul></>}
          <p className="text-xs text-[#777] mt-2">
            Counts/percentages validated against database exits{d.cached ? " · cached" : ""}.</p>
        </div>
      : <p className="text-sm text-[#555] mt-1">
          {cached.data?.configured === false
            ? "AI not configured — set OPENROUTER_API_KEY in backend .env."
            : "Summarize why deals are lost, with database-true counts."}</p>}
  </section>;
}

export function ContactAiSummary({ businessId, contactId }: {
  businessId: string; contactId: string }) {
  const qc = useQueryClient();
  const cached = useQuery({ queryKey: ["ai-contact", businessId, contactId],
    retry: false,
    queryFn: () => api.get<any>(
      `/api/v1/businesses/${businessId}/ai/contacts/${contactId}/summary/cached`) });
  const gen = useMutation({
    mutationFn: () => api.post<any>(
      `/api/v1/businesses/${businessId}/ai/contacts/${contactId}/summary`),
    onSuccess: () => qc.invalidateQueries(
      { queryKey: ["ai-contact", businessId, contactId] }) });
  const d = gen.data || (cached.data && !cached.data.empty ? cached.data : null);
  return <section className="card p-5" aria-label="AI contact summary">
    <div className="flex items-center gap-2">
      <Sparkles size={17} className="text-[#007A38]" />
      <h2 className="font-semibold flex-1">AI summary & next action</h2>
      <button className="btn-ghost !px-3 text-sm" disabled={gen.isPending}
        onClick={() => gen.mutate()}>{gen.isPending ? "Generating…" : d ? "Refresh" : "Generate"}</button>
    </div>
    {gen.isError
      ? <p className="text-sm text-[#92400E] mt-2">{errText(gen.error)}</p>
      : d ? <div className="text-sm mt-2 space-y-1">
          <p>{d.summary}</p>
          <p><span className="font-semibold">Next best action:</span> {d.next_best_action}</p>
          {(d.risks || []).map((r: string, i: number) =>
            <p key={i} className="text-[#92400E]">Risk: {r}</p>)}
        </div>
      : <p className="text-sm text-[#555] mt-1">
          {cached.data?.configured === false
            ? "AI not configured — set OPENROUTER_API_KEY in backend .env."
            : "No AI summary yet."}</p>}
  </section>;
}

export function PersonalizeBox({ businessId }: { businessId: string }) {
  const [contactId, setContactId] = useState("");
  const [template, setTemplate] = useState("");
  const contacts = useQuery({ queryKey: ["contacts", businessId, "ai-picker"],
    queryFn: () => api.get<any>(`/api/v1/businesses/${businessId}/contacts?limit=100`) });
  const rows = contacts.data?.items || contacts.data?.contacts || contacts.data || [];
  const gen = useMutation({
    mutationFn: () => api.post<any>(`/api/v1/businesses/${businessId}/ai/personalize`,
      { contact_business_id: contactId, template_text: template }) });
  return <section className="card p-5" aria-label="AI personalization">
    <div className="flex items-center gap-2">
      <Sparkles size={17} className="text-[#007A38]" />
      <h2 className="font-semibold">AI personalization</h2>
    </div>
    <p className="text-sm text-[#555] mt-1">
      Generate a first line from real contact/company fields. Review before sending.</p>
    <div className="flex flex-wrap gap-2 mt-3">
      <select className="input flex-1 min-w-[200px]" value={contactId}
        aria-label="Contact for personalization"
        onChange={e => setContactId(e.target.value)}>
        <option value="">Select contact…</option>
        {(Array.isArray(rows) ? rows : []).map((c: any) =>
          <option key={c.id} value={c.id}>
            {c.first_name} {c.last_name} {c.company_name ? `· ${c.company_name}` : ""}</option>)}
      </select>
      <input className="input flex-1 min-w-[200px]" placeholder="Template text (optional)"
        value={template} onChange={e => setTemplate(e.target.value)} />
      <button className="btn-primary text-sm" disabled={!contactId || gen.isPending}
        onClick={() => gen.mutate()}>{gen.isPending ? "Generating…" : "Generate"}</button>
    </div>
    {gen.isError && <p className="text-sm text-[#92400E] mt-2">{errText(gen.error)}</p>}
    {gen.data && <div className="mt-3 rounded-2xl bg-[#E3FAF5] p-3 text-sm space-y-1">
      {gen.data.subject && <p><span className="font-semibold">Subject:</span> {gen.data.subject}</p>}
      <p><span className="font-semibold">First line:</span> {gen.data.first_line}</p>
      {gen.data.body_text && <p className="whitespace-pre-wrap">{gen.data.body_text}</p>}
    </div>}
  </section>;
}

export function CopilotDrawer({ open, onClose }: {
  open: boolean; onClose: () => void }) {
  const { id, setPicked, memberships, isAll } = useAiBusiness();
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<any[]>([]);
  const ask = useMutation({
    mutationFn: (q: string) => api.post<any>(
      `/api/v1/businesses/${id}/ai/copilot`, { question: q }),
    onSuccess: (data, q) => { setHistory(h => [...h, { q, ...data }]); setQuestion(""); } });
  if (!open) return null;
  return <div className="fixed inset-0 z-40 bg-black/30" role="dialog" aria-label="AI copilot"
    onClick={onClose}>
    <aside className="absolute right-0 top-0 h-full w-full max-w-md bg-white shadow-xl flex flex-col"
      onClick={e => e.stopPropagation()}>
      <div className="flex items-center gap-2 p-4 border-b border-[#E5E7EB]">
        <Sparkles size={18} className="text-[#007A38]" />
        <h2 className="font-semibold flex-1">AI Copilot</h2>
        {isAll && <BizPicker value={id} onChange={setPicked} memberships={memberships} />}
        <button aria-label="Close copilot" className="p-2 rounded-full hover:bg-[#F0F2F1]"
          onClick={onClose}><X size={18} /></button>
      </div>
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {history.length === 0 && <p className="text-sm text-[#555]">
          Ask about revenue, funnel, stale deals or lost reasons. Answers use
          permission-scoped CRM data; actions are proposed, never executed.</p>}
        {history.map((h, i) => <div key={i} className="space-y-1">
          <p className="text-sm font-semibold">{h.q}</p>
          <p className="text-sm whitespace-pre-wrap">{h.answer}</p>
          {(h.cited_numbers || []).length > 0 &&
            <p className="text-xs text-[#555]">Numbers: {h.cited_numbers.join(" · ")}</p>}
          {(h.proposed_actions || []).map((a: string, j: number) =>
            <p key={j} className="text-sm text-[#007A38]">Proposed: {a}</p>)}
        </div>)}
        {ask.isError && <p className="text-sm text-[#92400E]">{errText(ask.error)}</p>}
      </div>
      <form className="p-4 border-t border-[#E5E7EB] flex gap-2"
        onSubmit={e => { e.preventDefault(); if (question.trim() && id) ask.mutate(question); }}>
        <input className="input flex-1" value={question} aria-label="Copilot question"
          placeholder="What is our MRR? Which deals are stale?"
          onChange={e => setQuestion(e.target.value)} />
        <button className="btn-primary !px-3" disabled={!id || ask.isPending || !question.trim()}
          aria-label="Ask copilot"><Send size={16} /></button>
      </form>
    </aside>
  </div>;
}

export function AiSettingsSection({ businessId }: { businessId?: string }) {
  const qc = useQueryClient();
  const [budget, setBudget] = useState("");
  const q = useQuery({ queryKey: ["ai-settings", businessId], enabled: !!businessId,
    retry: false,
    queryFn: () => api.get<any>(`/api/v1/businesses/${businessId}/ai/settings`) });
  const usage = useQuery({ queryKey: ["ai-usage", businessId], enabled: !!businessId,
    retry: false,
    queryFn: () => api.get<any>(`/api/v1/businesses/${businessId}/ai/usage?limit=20`) });
  const patch = useMutation({
    mutationFn: (data: any) => api.patch<any>(
      `/api/v1/businesses/${businessId}/ai/settings`, data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["ai-settings", businessId] }); } });
  const d = q.data;
  return <section className="card p-5" aria-label="AI settings">
    <div className="flex items-center gap-2">
      <Sparkles size={17} className="text-[#007A38]" />
      <h2 className="font-semibold flex-1">AI (OpenRouter)</h2>
      {d && <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${
        d.configured ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#FEF3C7] text-[#92400E]"}`}>
        {d.configured ? "Key configured" : "Not configured"}</span>}
    </div>
    {q.isError
      ? <p className="text-sm text-[#555] mt-2">AI settings need ai.view permission.</p>
      : !d ? <p className="text-sm text-[#555] mt-2">Loading…</p>
      : <div className="text-sm mt-3 space-y-3">
          {!d.configured && <p className="bg-[#FEF3C7] rounded-xl px-3 py-2">{d.setup_hint}</p>}
          <div className="grid sm:grid-cols-3 gap-3">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={d.enabled}
                onChange={e => patch.mutate({ enabled: e.target.checked })} /> Enabled</label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={d.auto_classify}
                onChange={e => patch.mutate({ auto_classify: e.target.checked })} />
              Auto-classify replies</label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={d.suggested_replies}
                onChange={e => patch.mutate({ suggested_replies: e.target.checked })} />
              Suggested replies</label>
          </div>
          <p>Models: {Object.entries(d.models).map(([k, v]) => `${k}: ${v}`).join(" · ")}</p>
          <p>Usage this month: <span className="font-semibold tabular-nums">
            ${(d.month_usage_microusd / 1e6).toFixed(4)}</span> of{" "}
            <span className="tabular-nums">${(d.monthly_budget_microusd / 1e6).toFixed(2)}</span> cap</p>
          <form className="flex gap-2" onSubmit={e => { e.preventDefault();
            const usd = parseFloat(budget);
            if (!Number.isNaN(usd)) patch.mutate(
              { monthly_budget_microusd: Math.round(usd * 1e6) }); }}>
            <input className="input !w-40" type="number" min="0" step="0.01"
              placeholder="Monthly cap USD" value={budget}
              onChange={e => setBudget(e.target.value)} aria-label="Monthly AI budget USD" />
            <button className="btn-ghost text-sm" disabled={patch.isPending}>Save cap</button>
          </form>
          {patch.isError && <p className="text-[#B91C1C]">{errText(patch.error)}</p>}
          {(usage.data?.logs || []).length > 0 && <div>
            <h3 className="font-semibold mb-1">Recent AI usage</h3>
            <ul className="space-y-1">{usage.data.logs.slice(0, 10).map((l: any) =>
              <li key={l.id} className="flex justify-between gap-2">
                <span>{l.task} · {l.model} · {l.status}</span>
                <span className="tabular-nums">{l.total_tokens} tok · ${(l.cost_microusd / 1e6).toFixed(4)}</span>
              </li>)}</ul></div>}
        </div>}
  </section>;
}
