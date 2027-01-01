import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity, AlertTriangle, Bot, Building2, CheckCircle2, ChevronDown,
  ChevronRight, Globe, Loader2, Lock, PlugZap, RefreshCw, ShieldCheck,
  Wrench, XCircle,
} from "lucide-react";
import { api } from "../lib/api";

/**
 * MCP + chatbot admin settings (owner/admin).
 * One tool registry powers external MCP clients and the in-CRM chatbot;
 * this panel controls the master/channel switches, per-business channel
 * overrides, per-group/per-tool enable + approval tier (global or
 * per-business scope), and shows call usage. null = inherit.
 */

type Tier = "auto" | "confirm" | "admin-only";
type TriState = boolean | null;
type Setting = { enabled: TriState; approval_tier: Tier | null } | null;

type SettingsBusiness = {
  business_id: string; business_name: string;
  external_enabled: TriState; chatbot_enabled: TriState;
  effective_external_enabled: boolean; effective_chatbot_enabled: boolean;
};
type McpSettingsData = {
  enabled: boolean; external_enabled: boolean; chatbot_enabled: boolean;
  businesses: SettingsBusiness[];
};
type Tool = {
  name: string; group: string; read_write: string; scope: string;
  description: string; default_enabled: boolean;
  default_approval_tier: Tier; tier_floor: Tier;
  setting: Setting; business_setting: Setting;
  effective_enabled: boolean;
  effective_enabled_external: boolean; effective_enabled_chatbot: boolean;
  effective_approval_tier: Tier;
  last_used_at: string | null; calls_30d: number; calls_total: number;
};
type ToolGroup = {
  group: string; label: string; default_enabled: boolean;
  setting: Setting; business_setting: Setting; tools: Tool[];
};
type ToolsData = {
  business_id: string | null; master_enabled: boolean;
  external_enabled: boolean; chatbot_enabled: boolean; groups: ToolGroup[];
};
type UsageBucket = {
  calls?: number; success?: number; errors?: number;
  success_rate?: number | null; avg_latency_ms?: number | null;
  p95_latency_ms?: number | null; last_used_at?: string | null;
  tool?: string; source?: string; user_name?: string | null;
  business_name?: string | null; date?: string;
};
type RecentLog = {
  id: string; source: string; tool: string; group?: string | null;
  business_name?: string | null; user_name?: string | null;
  success: boolean; error_code?: string | null;
  approval_tier?: string | null; latency_ms?: number | null;
  args_summary?: unknown; created_at: string;
};
type UsageData = {
  range?: { days?: number; from?: string; to?: string };
  totals: {
    calls: number; success: number; errors: number;
    success_rate: number | null; avg_latency_ms: number | null;
    p50_latency_ms: number | null; p95_latency_ms: number | null;
    last_used_at: string | null;
  };
  by_tool?: UsageBucket[]; by_user?: UsageBucket[];
  by_business?: UsageBucket[]; by_source?: UsageBucket[];
  by_day?: UsageBucket[]; recent_logs?: RecentLog[];
};

const TIERS: Tier[] = ["auto", "confirm", "admin-only"];
const TIER_RANK: Record<Tier, number> = { auto: 0, confirm: 1, "admin-only": 2 };
const TIER_LABEL: Record<Tier, string> = {
  auto: "Auto", confirm: "Confirm", "admin-only": "Admin only",
};

const errText = (e: unknown) => (e instanceof Error ? e.message : "Request failed");
const fmtInt = (v?: number | null) =>
  v == null ? "—" : Math.round(v).toLocaleString("en-US");
const fmtMs = (v?: number | null) => (v == null ? "—" : `${fmtInt(v)} ms`);
const fmtRate = (v?: number | null) =>
  v == null ? "—" : `${(v <= 1 ? v * 100 : v).toFixed(1)}%`;
const fmtDateTime = (v?: string | null) => {
  if (!v) return "Never";
  const d = new Date(v);
  return Number.isNaN(d.getTime())
    ? v
    : d.toLocaleString("en-GB", {
        day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
      });
};
const sourceLabel = (s?: string | null) =>
  s === "mcp_external" ? "External MCP" : s === "chatbot" ? "Chatbot" : (s ?? "—");
const argsText = (v: unknown): string => {
  if (v == null) return "—";
  if (typeof v === "string") return v || "—";
  try {
    const s = JSON.stringify(v);
    return s === "{}" || s === "[]" ? "—" : s;
  } catch {
    return "—";
  }
};

/* ---------- small controls ---------- */

function Switch({ checked, disabled, label, onChange }: {
  checked: boolean; disabled?: boolean; label: string;
  onChange: (v: boolean) => void;
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label}
      disabled={disabled} onClick={() => onChange(!checked)}
      className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50 ${
        checked ? "bg-[#00B14F]" : "bg-[#C9C9C9]"}`}>
      <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
        checked ? "left-[22px]" : "left-0.5"}`} />
    </button>
  );
}

function TriStateControl({ value, disabled, label, onChange }: {
  value: TriState; disabled?: boolean; label: string;
  onChange: (v: TriState) => void;
}) {
  const options: { v: TriState; text: string }[] = [
    { v: null, text: "Inherit" }, { v: true, text: "On" }, { v: false, text: "Off" },
  ];
  return (
    <div className="inline-flex rounded-full border border-[#E5E7EB] bg-[#F7F7F7] p-0.5"
      role="group" aria-label={label}>
      {options.map(o => (
        <button key={o.text} type="button" disabled={disabled}
          aria-pressed={value === o.v} onClick={() => onChange(o.v)}
          className={`rounded-full px-2.5 py-1 text-xs font-semibold transition-colors disabled:opacity-50 ${
            value === o.v
              ? o.v === false
                ? "bg-[#2E2E2E] text-white"
                : "bg-[#00B14F] text-white"
              : "text-[#555] hover:text-[#2E2E2E]"}`}>
          {o.text}
        </button>
      ))}
    </div>
  );
}

function Badge({ on, children }: { on: boolean; children: string }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold ${
      on ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#F0F2F1] text-[#777]"}`}>
      {on ? <CheckCircle2 size={12} /> : <XCircle size={12} />}{children}
    </span>
  );
}

function TierSelect({ value, floor, effective, disabled, label, onChange }: {
  value: Tier | null; floor?: Tier; effective?: Tier;
  disabled?: boolean; label: string; onChange: (v: Tier | null) => void;
}) {
  return (
    <select aria-label={label} disabled={disabled}
      className="input !h-9 !w-auto text-[13px] disabled:opacity-50"
      value={value ?? ""}
      onChange={e => onChange(e.target.value === "" ? null : (e.target.value as Tier))}>
      <option value="">
        Inherit{effective ? ` (${TIER_LABEL[effective]})` : ""}
      </option>
      {TIERS.map(t => {
        const belowFloor = floor != null && TIER_RANK[t] < TIER_RANK[floor];
        return (
          <option key={t} value={t} disabled={belowFloor}>
            {TIER_LABEL[t]}{belowFloor ? ` — below floor (${TIER_LABEL[floor]})` : ""}
          </option>
        );
      })}
    </select>
  );
}

function ErrorBox({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-xl bg-[#FEE2E2] px-4 py-3 text-sm text-[#B91C1C]">
      <AlertTriangle size={16} className="shrink-0" />
      <span className="min-w-0 flex-1">{message}</span>
      <button type="button" className="btn-ghost inline-flex items-center gap-1.5 !py-1.5 text-[13px]"
        onClick={onRetry}>
        <RefreshCw size={14} /> Retry
      </button>
    </div>
  );
}

function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="h-12 animate-pulse rounded-xl bg-[#F0F2F1]" />
      ))}
    </div>
  );
}

/* ---------- main component ---------- */

export default function McpSettings({ businesses }: {
  businesses: { id: string; name: string }[];
}) {
  const qc = useQueryClient();
  const [scopeBusinessId, setScopeBusinessId] = useState<string>("");
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  const [days, setDays] = useState(30);
  const [source, setSource] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const settings = useQuery({
    queryKey: ["mcp-settings"],
    queryFn: () => api.get<McpSettingsData>("/api/v1/mcp/settings"),
  });
  const tools = useQuery({
    queryKey: ["mcp-tools", scopeBusinessId],
    queryFn: () => api.get<ToolsData>(
      `/api/v1/mcp/tools${scopeBusinessId ? `?business_id=${encodeURIComponent(scopeBusinessId)}` : ""}`),
  });
  const usage = useQuery({
    queryKey: ["mcp-usage", days, source],
    queryFn: () => api.get<UsageData>(
      `/api/v1/mcp/usage?days=${days}${source ? `&source=${encodeURIComponent(source)}` : ""}`),
  });

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["mcp-settings"] });
    void qc.invalidateQueries({ queryKey: ["mcp-tools"] });
  };
  const onError = (e: unknown) => setNotice(errText(e));

  const patchSettings = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.patch<McpSettingsData>("/api/v1/mcp/settings", body),
    onSuccess: data => {
      qc.setQueryData(["mcp-settings"], data);
      void qc.invalidateQueries({ queryKey: ["mcp-tools"] });
      setNotice(null);
    },
    onError,
  });
  const patchTool = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.patch<unknown>("/api/v1/mcp/tools", body),
    onSuccess: () => { invalidate(); setNotice(null); },
    onError,
  });
  const busy = patchSettings.isPending || patchTool.isPending;

  const scopeName = scopeBusinessId
    ? (businesses.find(b => b.id === scopeBusinessId)?.name ?? "Selected business")
    : null;
  const scoped = (s: Setting, bs: Setting): Setting =>
    scopeBusinessId ? bs : s;

  const totals = usage.data?.totals;
  const bySource = usage.data?.by_source ?? [];
  const sourceMax = Math.max(1, ...bySource.map(b => b.calls ?? 0));
  const toolCount = useMemo(
    () => (tools.data?.groups ?? []).reduce((n, g) => n + g.tools.length, 0),
    [tools.data]);

  return (
    <div className="space-y-4">
      <div>
        <h2 className="flex items-center gap-2 text-lg font-semibold">
          <PlugZap size={20} className="text-[#00B14F]" /> MCP &amp; chatbot
        </h2>
        <p className="mt-1 text-sm text-[#555]">
          One tool registry powers external MCP clients and the in-CRM chatbot.
          Everything is off until you enable it here; disabled tools are never
          listed or callable. Approval tiers can be raised freely but never
          lowered below a tool&apos;s floor.
        </p>
      </div>

      {notice && (
        <div className="flex items-center gap-3 rounded-xl bg-[#FEE2E2] px-4 py-3 text-sm text-[#B91C1C]" role="alert">
          <AlertTriangle size={16} className="shrink-0" />
          <span className="flex-1">{notice}</span>
          <button type="button" className="font-semibold underline" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      )}

      {/* ---- master + channels ---- */}
      <section className="card p-5" aria-label="MCP master and channel switches">
        <h3 className="text-[15px] font-semibold">Access switches</h3>
        {settings.isPending ? <div className="mt-4"><Skeleton /></div>
          : settings.isError ? (
            <div className="mt-4">
              <ErrorBox message={errText(settings.error)} onRetry={() => void settings.refetch()} />
            </div>
          ) : settings.data && (
            <>
              <div className="mt-4 divide-y divide-[#E5E7EB]">
                {([
                  { key: "enabled", icon: <ShieldCheck size={18} />, title: "Master switch",
                    hint: "Off blocks every MCP and chatbot tool call, whatever the other switches say.",
                    value: settings.data.enabled },
                  { key: "external_enabled", icon: <Globe size={18} />, title: "External MCP clients",
                    hint: "AI clients connecting over MCP with an API key or your login.",
                    value: settings.data.external_enabled },
                  { key: "chatbot_enabled", icon: <Bot size={18} />, title: "In-CRM chatbot",
                    hint: "The assistant inside this CRM, acting as the signed-in user.",
                    value: settings.data.chatbot_enabled },
                ] as const).map(row => (
                  <div key={row.key} className="flex items-center gap-3 py-3">
                    <span className="text-[#00B14F]">{row.icon}</span>
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold">{row.title}</p>
                      <p className="text-[13px] text-[#777]">{row.hint}</p>
                    </div>
                    <Badge on={row.value && (row.key === "enabled" || settings.data.enabled)}>
                      {row.value ? "On" : "Off"}
                    </Badge>
                    <Switch label={row.title} checked={row.value} disabled={busy}
                      onChange={v => patchSettings.mutate({ [row.key]: v })} />
                  </div>
                ))}
              </div>
              {!settings.data.enabled && (
                <p className="mt-3 rounded-xl bg-[#FEF3C7] px-4 py-3 text-sm text-[#92400E]">
                  The master switch is off, so no tool is reachable right now —
                  channel and per-business settings below only take effect once it is on.
                </p>
              )}

              <h4 className="mt-6 flex items-center gap-2 text-sm font-semibold">
                <Building2 size={16} /> Per-business channel overrides
              </h4>
              <p className="mt-1 text-[13px] text-[#777]">
                Inherit follows the global channel switch above.
              </p>
              {settings.data.businesses.length === 0 ? (
                <p className="mt-3 text-sm text-[#777]">
                  No businesses you administer yet.
                </p>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[640px] text-left text-[13px]">
                    <thead>
                      <tr className="border-b border-[#E5E7EB] text-xs font-semibold text-[#777]">
                        <th className="py-2 pr-3">Business</th>
                        <th className="py-2 pr-3">External MCP</th>
                        <th className="py-2 pr-3">Chatbot</th>
                        <th className="py-2">Effective now</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E5E7EB]">
                      {settings.data.businesses.map(b => (
                        <tr key={b.business_id}>
                          <td className="py-2.5 pr-3 font-semibold">{b.business_name}</td>
                          <td className="py-2.5 pr-3">
                            <TriStateControl value={b.external_enabled} disabled={busy}
                              label={`External MCP for ${b.business_name}`}
                              onChange={v => patchSettings.mutate({
                                businesses: [{ business_id: b.business_id, external_enabled: v }],
                              })} />
                          </td>
                          <td className="py-2.5 pr-3">
                            <TriStateControl value={b.chatbot_enabled} disabled={busy}
                              label={`Chatbot for ${b.business_name}`}
                              onChange={v => patchSettings.mutate({
                                businesses: [{ business_id: b.business_id, chatbot_enabled: v }],
                              })} />
                          </td>
                          <td className="py-2.5">
                            <span className="flex flex-wrap gap-1.5">
                              <Badge on={b.effective_external_enabled}>External</Badge>
                              <Badge on={b.effective_chatbot_enabled}>Chatbot</Badge>
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
      </section>

      {/* ---- tools ---- */}
      <section className="card p-5" aria-label="MCP tools">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-0 flex-1">
            <h3 className="flex items-center gap-2 text-[15px] font-semibold">
              <Wrench size={18} className="text-[#00B14F]" /> Tools
              {toolCount > 0 && <span className="text-[13px] font-normal text-[#777]">({toolCount})</span>}
            </h3>
            <p className="mt-1 text-[13px] text-[#777]">
              {scopeName
                ? <>Editing overrides for <strong>{scopeName}</strong> only; Inherit follows the global setting, then the group, then the catalog default.</>
                : <>Editing global settings for all businesses; Inherit follows the group setting, then the catalog default. Admin/system tools stay off until enabled individually.</>}
            </p>
          </div>
          <label className="text-[13px] font-medium">
            <span className="mb-1 block text-[#555]">Overrides for</span>
            <select className="input !w-auto min-w-52" value={scopeBusinessId}
              onChange={e => setScopeBusinessId(e.target.value)}
              aria-label="Business for tool overrides">
              <option value="">All businesses (global)</option>
              {businesses.map(b => (
                <option key={b.id} value={b.id}>{b.name}</option>
              ))}
            </select>
          </label>
        </div>

        {tools.isPending ? <div className="mt-4"><Skeleton rows={4} /></div>
          : tools.isError ? (
            <div className="mt-4">
              <ErrorBox message={errText(tools.error)} onRetry={() => void tools.refetch()} />
            </div>
          ) : !tools.data || tools.data.groups.length === 0 ? (
            <p className="mt-4 rounded-xl bg-[#F7F7F7] px-4 py-6 text-center text-sm text-[#777]">
              No tools are registered yet.
            </p>
          ) : (
            <div className="mt-4 space-y-3">
              {tools.data.groups.map(group => {
                const gSetting = scoped(group.setting, group.business_setting);
                const open = openGroups[group.group] ?? true;
                const enabledCount = group.tools.filter(t => t.effective_enabled).length;
                return (
                  <div key={group.group} className="rounded-2xl border border-[#E5E7EB]">
                    <div className="flex flex-wrap items-center gap-3 px-4 py-3">
                      <button type="button" aria-expanded={open}
                        aria-label={`${open ? "Collapse" : "Expand"} ${group.label}`}
                        className="flex min-w-0 flex-1 items-center gap-2 text-left"
                        onClick={() => setOpenGroups(s => ({ ...s, [group.group]: !open }))}>
                        {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                        <span className="min-w-0">
                          <span className="block truncate text-sm font-semibold">{group.label}</span>
                          <span className="block text-xs text-[#777]">
                            {group.group} · {enabledCount}/{group.tools.length} enabled
                            {" "}· group default {group.default_enabled ? "on" : "off"}
                          </span>
                        </span>
                      </button>
                      <label className="flex items-center gap-2 text-xs font-medium text-[#555]">
                        Group
                        <TriStateControl value={gSetting?.enabled ?? null} disabled={busy}
                          label={`Group ${group.label} enabled`}
                          onChange={v => patchTool.mutate({
                            group: group.group,
                            ...(scopeBusinessId ? { business_id: scopeBusinessId } : {}),
                            enabled: v,
                          })} />
                      </label>
                      <label className="flex items-center gap-2 text-xs font-medium text-[#555]">
                        Tier
                        <TierSelect value={gSetting?.approval_tier ?? null} disabled={busy}
                          label={`Group ${group.label} approval tier`}
                          onChange={v => patchTool.mutate({
                            group: group.group,
                            ...(scopeBusinessId ? { business_id: scopeBusinessId } : {}),
                            approval_tier: v,
                          })} />
                      </label>
                    </div>

                    {open && (
                      group.tools.length === 0 ? (
                        <p className="border-t border-[#E5E7EB] px-4 py-4 text-sm text-[#777]">
                          No tools in this group yet.
                        </p>
                      ) : (
                        <div className="overflow-x-auto border-t border-[#E5E7EB]">
                          <table className="w-full min-w-[880px] text-left text-[13px]">
                            <thead>
                              <tr className="border-b border-[#E5E7EB] text-xs font-semibold text-[#777]">
                                <th className="px-4 py-2">Tool</th>
                                <th className="px-3 py-2">Enabled</th>
                                <th className="px-3 py-2">Approval tier</th>
                                <th className="px-3 py-2">Effective</th>
                                <th className="px-3 py-2 text-right">Calls 30d / total</th>
                                <th className="px-4 py-2 text-right">Last used</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-[#E5E7EB]">
                              {group.tools.map(tool => {
                                const tSetting = scoped(tool.setting, tool.business_setting);
                                const other = scopeBusinessId ? tool.setting : null;
                                return (
                                  <tr key={tool.name} className="align-top hover:bg-[#F7FAF8]">
                                    <td className="max-w-72 px-4 py-3">
                                      <p className="font-mono text-[13px] font-semibold">{tool.name}</p>
                                      <p className="mt-0.5 text-xs text-[#777]">{tool.description}</p>
                                      <p className="mt-1.5 flex flex-wrap gap-1.5">
                                        <span className="rounded-full bg-[#F0F2F1] px-2 py-0.5 text-xs font-medium text-[#555]">
                                          {tool.read_write}
                                        </span>
                                        <span className="rounded-full bg-[#F0F2F1] px-2 py-0.5 text-xs font-medium text-[#555]">
                                          {tool.scope}
                                        </span>
                                        <span className="rounded-full bg-[#F0F2F1] px-2 py-0.5 text-xs font-medium text-[#555]">
                                          default {tool.default_enabled ? "on" : "off"} · {TIER_LABEL[tool.default_approval_tier]}
                                        </span>
                                        {tool.tier_floor !== "auto" && (
                                          <span className="inline-flex items-center gap-1 rounded-full bg-[#FEF3C7] px-2 py-0.5 text-xs font-medium text-[#92400E]">
                                            <Lock size={11} /> floor {TIER_LABEL[tool.tier_floor]}
                                          </span>
                                        )}
                                        {other && (other.enabled != null || other.approval_tier) && (
                                          <span className="rounded-full bg-[#DBEAFE] px-2 py-0.5 text-xs font-medium text-[#1D4ED8]">
                                            global: {other.enabled == null ? "inherit" : other.enabled ? "on" : "off"}
                                            {other.approval_tier ? ` · ${TIER_LABEL[other.approval_tier]}` : ""}
                                          </span>
                                        )}
                                      </p>
                                    </td>
                                    <td className="px-3 py-3">
                                      <TriStateControl value={tSetting?.enabled ?? null} disabled={busy}
                                        label={`${tool.name} enabled`}
                                        onChange={v => patchTool.mutate({
                                          tool_name: tool.name,
                                          ...(scopeBusinessId ? { business_id: scopeBusinessId } : {}),
                                          enabled: v,
                                        })} />
                                    </td>
                                    <td className="px-3 py-3">
                                      <TierSelect value={tSetting?.approval_tier ?? null}
                                        floor={tool.tier_floor}
                                        effective={tool.effective_approval_tier}
                                        disabled={busy}
                                        label={`${tool.name} approval tier`}
                                        onChange={v => patchTool.mutate({
                                          tool_name: tool.name,
                                          ...(scopeBusinessId ? { business_id: scopeBusinessId } : {}),
                                          approval_tier: v,
                                        })} />
                                    </td>
                                    <td className="px-3 py-3">
                                      <span className="flex flex-wrap gap-1.5">
                                        <Badge on={tool.effective_enabled_external}>External</Badge>
                                        <Badge on={tool.effective_enabled_chatbot}>Chatbot</Badge>
                                      </span>
                                      <span className="mt-1 block text-xs text-[#777]">
                                        {TIER_LABEL[tool.effective_approval_tier]}
                                      </span>
                                    </td>
                                    <td className="px-3 py-3 text-right tabular-nums">
                                      {fmtInt(tool.calls_30d)} / {fmtInt(tool.calls_total)}
                                    </td>
                                    <td className="px-4 py-3 text-right text-[#555]">
                                      {fmtDateTime(tool.last_used_at)}
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      )
                    )}
                  </div>
                );
              })}
            </div>
          )}
      </section>

      {/* ---- usage ---- */}
      <section className="card p-5" aria-label="MCP usage">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-0 flex-1">
            <h3 className="flex items-center gap-2 text-[15px] font-semibold">
              <Activity size={18} className="text-[#00B14F]" /> Usage
            </h3>
            <p className="mt-1 text-[13px] text-[#777]">
              Every external MCP and chatbot tool call, with arguments redacted.
            </p>
          </div>
          <label className="text-[13px] font-medium">
            <span className="mb-1 block text-[#555]">Source</span>
            <select className="input !w-auto" value={source} aria-label="Usage source"
              onChange={e => setSource(e.target.value)}>
              <option value="">All sources</option>
              <option value="mcp_external">External MCP</option>
              <option value="chatbot">Chatbot</option>
            </select>
          </label>
          <label className="text-[13px] font-medium">
            <span className="mb-1 block text-[#555]">Period</span>
            <select className="input !w-auto" value={days} aria-label="Usage period in days"
              onChange={e => setDays(Number(e.target.value))}>
              {[7, 30, 90, 365].map(d => (
                <option key={d} value={d}>Last {d} days</option>
              ))}
            </select>
          </label>
          <button type="button" className="btn-ghost inline-flex items-center gap-1.5"
            onClick={() => void usage.refetch()} disabled={usage.isFetching}>
            {usage.isFetching
              ? <Loader2 size={15} className="animate-spin" />
              : <RefreshCw size={15} />} Refresh
          </button>
        </div>

        {usage.isPending ? <div className="mt-4"><Skeleton rows={4} /></div>
          : usage.isError ? (
            <div className="mt-4">
              <ErrorBox message={errText(usage.error)} onRetry={() => void usage.refetch()} />
            </div>
          ) : totals && (
            <>
              <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
                {[
                  { label: "Calls", value: fmtInt(totals.calls),
                    hint: `Last used ${fmtDateTime(totals.last_used_at)}` },
                  { label: "Success rate", value: fmtRate(totals.success_rate),
                    hint: `${fmtInt(totals.success)} ok · ${fmtInt(totals.errors)} errors` },
                  { label: "Avg latency", value: fmtMs(totals.avg_latency_ms),
                    hint: `p50 ${fmtMs(totals.p50_latency_ms)}` },
                  { label: "p95 latency", value: fmtMs(totals.p95_latency_ms),
                    hint: `Last ${days} days` },
                ].map(card => (
                  <div key={card.label} className="rounded-2xl bg-[#F7F7F7] p-4">
                    <p className="text-xs font-semibold text-[#777]">{card.label}</p>
                    <p className="mt-1 text-[26px] font-semibold leading-8 tabular-nums">{card.value}</p>
                    <p className="text-xs text-[#777]">{card.hint}</p>
                  </div>
                ))}
              </div>

              {totals.calls === 0 ? (
                <p className="mt-4 rounded-xl bg-[#F7F7F7] px-4 py-6 text-center text-sm text-[#777]">
                  No tool calls in this period yet. Enable the master switch and a
                  channel above, then calls from MCP clients and the chatbot will
                  appear here.
                </p>
              ) : (
                <>
                  <div className="mt-5 grid gap-5 lg:grid-cols-2">
                    <div>
                      <h4 className="text-sm font-semibold">By source</h4>
                      {bySource.length === 0
                        ? <p className="mt-2 text-sm text-[#777]">No calls.</p>
                        : (
                          <ul className="mt-2 space-y-2.5">
                            {bySource.map(b => (
                              <li key={b.source ?? "unknown"}>
                                <div className="flex items-baseline justify-between gap-3 text-[13px]">
                                  <span className="font-medium">{sourceLabel(b.source)}</span>
                                  <span className="tabular-nums text-[#555]">
                                    {fmtInt(b.calls)} calls · {fmtRate(b.success_rate)} ok
                                  </span>
                                </div>
                                <div className="mt-1 h-2 overflow-hidden rounded-full bg-[#F0F2F1]">
                                  <div className="h-full rounded-full bg-[#00B14F]"
                                    style={{ width: `${Math.round(((b.calls ?? 0) / sourceMax) * 100)}%` }} />
                                </div>
                              </li>
                            ))}
                          </ul>
                        )}
                      {(usage.data?.by_business?.length ?? 0) > 0 && (
                        <>
                          <h4 className="mt-5 text-sm font-semibold">By business</h4>
                          <ul className="mt-2 space-y-1 text-[13px]">
                            {usage.data!.by_business!.map((b, i) => (
                              <li key={i} className="flex justify-between gap-3">
                                <span className="truncate">{b.business_name ?? "—"}</span>
                                <span className="tabular-nums text-[#555]">
                                  {fmtInt(b.calls)} · {fmtRate(b.success_rate)}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </>
                      )}
                      {(usage.data?.by_user?.length ?? 0) > 0 && (
                        <>
                          <h4 className="mt-5 text-sm font-semibold">By user</h4>
                          <ul className="mt-2 space-y-1 text-[13px]">
                            {usage.data!.by_user!.slice(0, 8).map((b, i) => (
                              <li key={i} className="flex justify-between gap-3">
                                <span className="truncate">{b.user_name ?? "API key / system"}</span>
                                <span className="tabular-nums text-[#555]">
                                  {fmtInt(b.calls)} · {fmtRate(b.success_rate)}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </>
                      )}
                    </div>

                    <div>
                      <h4 className="text-sm font-semibold">By tool</h4>
                      {(usage.data?.by_tool?.length ?? 0) === 0
                        ? <p className="mt-2 text-sm text-[#777]">No calls.</p>
                        : (
                          <div className="mt-2 overflow-x-auto">
                            <table className="w-full min-w-[380px] text-left text-[13px]">
                              <thead>
                                <tr className="border-b border-[#E5E7EB] text-xs font-semibold text-[#777]">
                                  <th className="py-2 pr-3">Tool</th>
                                  <th className="py-2 pr-3 text-right">Calls</th>
                                  <th className="py-2 pr-3 text-right">Success</th>
                                  <th className="py-2 text-right">Avg / p95</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-[#E5E7EB]">
                                {usage.data!.by_tool!.map(b => (
                                  <tr key={b.tool ?? "unknown"}>
                                    <td className="py-2 pr-3 font-mono text-xs">{b.tool ?? "—"}</td>
                                    <td className="py-2 pr-3 text-right tabular-nums">{fmtInt(b.calls)}</td>
                                    <td className="py-2 pr-3 text-right tabular-nums">{fmtRate(b.success_rate)}</td>
                                    <td className="py-2 text-right tabular-nums text-[#555]">
                                      {fmtMs(b.avg_latency_ms)} / {fmtMs(b.p95_latency_ms)}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                    </div>
                  </div>

                  <h4 className="mt-6 text-sm font-semibold">Recent calls</h4>
                  {(usage.data?.recent_logs?.length ?? 0) === 0
                    ? <p className="mt-2 text-sm text-[#777]">No recent calls.</p>
                    : (
                      <div className="mt-2 overflow-x-auto">
                        <table className="w-full min-w-[820px] text-left text-[13px]">
                          <thead>
                            <tr className="border-b border-[#E5E7EB] text-xs font-semibold text-[#777]">
                              <th className="py-2 pr-3">When</th>
                              <th className="py-2 pr-3">Tool</th>
                              <th className="py-2 pr-3">Source</th>
                              <th className="py-2 pr-3">Business / user</th>
                              <th className="py-2 pr-3">Result</th>
                              <th className="py-2 pr-3 text-right">Latency</th>
                              <th className="py-2">Arguments (redacted)</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#E5E7EB]">
                            {usage.data!.recent_logs!.map(log => (
                              <tr key={log.id} className="align-top hover:bg-[#F7FAF8]">
                                <td className="whitespace-nowrap py-2 pr-3 text-[#555]">
                                  {fmtDateTime(log.created_at)}
                                </td>
                                <td className="py-2 pr-3">
                                  <span className="font-mono text-xs font-semibold">{log.tool}</span>
                                  {log.approval_tier && (
                                    <span className="block text-xs text-[#777]">{log.approval_tier}</span>
                                  )}
                                </td>
                                <td className="whitespace-nowrap py-2 pr-3">{sourceLabel(log.source)}</td>
                                <td className="py-2 pr-3">
                                  {log.business_name ?? "—"}
                                  <span className="block text-xs text-[#777]">{log.user_name ?? "—"}</span>
                                </td>
                                <td className="py-2 pr-3">
                                  {log.success
                                    ? <Badge on>Success</Badge>
                                    : (
                                      <span className="inline-flex items-center gap-1 rounded-full bg-[#FEE2E2] px-2 py-0.5 text-xs font-semibold text-[#B91C1C]">
                                        <XCircle size={12} />{log.error_code ?? "Error"}
                                      </span>
                                    )}
                                </td>
                                <td className="py-2 pr-3 text-right tabular-nums">{fmtMs(log.latency_ms)}</td>
                                <td className="max-w-64 py-2">
                                  <span className="block truncate font-mono text-xs text-[#555]"
                                    title={argsText(log.args_summary)}>
                                    {argsText(log.args_summary)}
                                  </span>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                </>
              )}
            </>
          )}
      </section>
    </div>
  );
}
