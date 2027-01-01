import { useEffect, useMemo, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle, AlertTriangle, Check, ChevronLeft, ChevronRight, Copy,
  FilterX, OctagonAlert, RefreshCw, ScrollText, Search, Trash2, X,
} from "lucide-react";
import { api, type Business } from "../lib/api";
import { errText, errorStatus } from "../lib/email";

/* Settings -> Logs (All Businesses, Owner/Admin only).
   Backend: /api/v1/admin/logs — grouped error/warning entries with
   occurrence counts, detail (stack trace + context), bulk delete and
   capture/retention settings. */

interface AdminLogItem {
  id: string;
  level: string;
  source: string | null;
  message: string;
  exception_type: string | null;
  request_id: string | null;
  method: string | null;
  path: string | null;
  status_code: number | null;
  user_id: string | null;
  user_name: string | null;
  business_id: string | null;
  business_name: string | null;
  occurrence_count: number;
  first_seen_at: string | null;
  last_seen_at: string | null;
  created_at: string;
}

interface AdminLogDetail extends AdminLogItem {
  stack_trace?: string | null;
  context?: unknown;
  fingerprint?: string | null;
}

interface LogSettings {
  capture_warnings: boolean;
  retention_days?: number | null;
  max_rows?: number | null;
}

interface LogsResponse {
  items: AdminLogItem[];
  total: number;
  page: number;
  page_size: number;
  counts: { error: number; warning: number; critical: number; total: number };
  settings?: LogSettings;
}

type PageSize = 10 | 50 | 100;
type SettingsPayload = {
  capture_warnings: boolean;
  retention_days?: number;
  max_rows?: number;
};

const BASE = "/api/v1/admin/logs";

const fmtTime = (iso: string | null | undefined) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
};

const levelBadge = (level: string) => {
  switch (level.toLowerCase()) {
    case "critical": return "bg-[#DC2626] text-white";
    case "error": return "bg-[#FEE2E2] text-[#B91C1C]";
    case "warning": return "bg-[#FEF3C7] text-[#92400E]";
    default: return "bg-[#F0F2F1] text-[#555]";
  }
};

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

/** Settings may come back bare or wrapped as { settings: {...} }. */
function unwrapSettings(data: unknown): LogSettings | undefined {
  if (!isRecord(data)) return undefined;
  const inner = isRecord(data.settings) ? data.settings : data;
  if (typeof inner.capture_warnings !== "boolean") return undefined;
  const out: LogSettings = { capture_warnings: inner.capture_warnings };
  if ("retention_days" in inner) {
    out.retention_days = typeof inner.retention_days === "number" ? inner.retention_days : null;
  }
  if ("max_rows" in inner) {
    out.max_rows = typeof inner.max_rows === "number" ? inner.max_rows : null;
  }
  return out;
}

function contextText(context: unknown): string {
  if (context === null || context === undefined) return "";
  if (typeof context === "string") return context;
  try { return JSON.stringify(context, null, 2); } catch { return String(context); }
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    ta.remove();
    return ok;
  }
}

function Toggle({ checked, onChange, label, disabled }: {
  checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean;
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label}
      disabled={disabled} onClick={() => onChange(!checked)}
      className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50 ${checked ? "bg-[#00B14F]" : "bg-[#C9C9C9]"}`}>
      <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${checked ? "left-[22px]" : "left-0.5"}`} />
    </button>
  );
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<"idle" | "done" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const t = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(t);
  }, [state]);
  return (
    <button type="button" className="btn-ghost inline-flex items-center gap-1.5 text-xs"
      aria-label={label}
      onClick={async () => setState(await copyText(text) ? "done" : "failed")}>
      {state === "done" ? <Check size={14} /> : <Copy size={14} />}
      {state === "done" ? "Copied" : state === "failed" ? "Copy failed" : "Copy"}
    </button>
  );
}

function DetailDrawer({ item, onClose, onDelete, deleting }: {
  item: AdminLogItem; onClose: () => void;
  onDelete: (item: AdminLogItem) => void; deleting: boolean;
}) {
  const detail = useQuery({
    queryKey: ["admin-log-detail", item.id],
    queryFn: async () => {
      const data = await api.get<AdminLogDetail | { item: AdminLogDetail }>(
        `${BASE}/${encodeURIComponent(item.id)}`);
      return isRecord(data) && isRecord(data.item)
        ? data.item as unknown as AdminLogDetail
        : data as AdminLogDetail;
    },
  });
  const d = detail.data;
  const stack = d?.stack_trace ?? "";
  const ctx = contextText(d?.context);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const rows: [string, string][] = [
    ["Level", item.level],
    ["Source", item.source || "—"],
    ["Exception", item.exception_type || "—"],
    ["Request", [item.method, item.path].filter(Boolean).join(" ") || "—"],
    ["Status code", item.status_code != null ? String(item.status_code) : "—"],
    ["Request ID", item.request_id || "—"],
    ["Business", item.business_name || "—"],
    ["User", item.user_name || "—"],
    ["Occurrences", String(item.occurrence_count)],
    ["First seen", fmtTime(item.first_seen_at ?? item.created_at)],
    ["Last seen", fmtTime(item.last_seen_at ?? item.created_at)],
    ["Fingerprint", d?.fingerprint || "—"],
  ];

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true"
      aria-label="Log detail">
      <button type="button" aria-label="Close log detail" onClick={onClose}
        className="absolute inset-0 bg-black/40" />
      <div className="relative flex h-full w-full flex-col overflow-y-auto bg-white shadow-xl sm:max-w-[640px]">
        <div className="flex items-start justify-between gap-3 border-b border-[#E5E7EB] p-5">
          <div className="min-w-0">
            <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-semibold capitalize ${levelBadge(item.level)}`}>
              {item.level}
            </span>
            <h2 className="mt-2 break-words text-[15px] font-semibold">{item.message}</h2>
          </div>
          <button type="button" onClick={onClose} aria-label="Close"
            className="btn-ghost shrink-0 !px-2.5"><X size={16} /></button>
        </div>

        <div className="space-y-5 p-5">
          <dl className="grid grid-cols-1 gap-x-4 gap-y-2 text-sm min-[480px]:grid-cols-2">
            {rows.map(([k, v]) => (
              <div key={k} className="min-w-0">
                <dt className="text-xs font-semibold uppercase tracking-wide text-[#777]">{k}</dt>
                <dd className="break-words">{v}</dd>
              </div>
            ))}
          </dl>

          {detail.isPending ? (
            <div className="space-y-2" aria-label="Loading log detail">
              {[0, 1, 2].map(i => <div key={i} className="h-4 animate-pulse rounded bg-[#F0F2F1]" />)}
            </div>
          ) : detail.isError ? (
            <div className="rounded-xl bg-[#FEE2E2] px-4 py-3 text-sm text-[#B91C1C]">
              <p>Could not load the full detail: {errText(detail.error, "Request failed")}</p>
              <button type="button" className="mt-2 font-semibold underline"
                onClick={() => detail.refetch()}>Retry</button>
            </div>
          ) : (
            <>
              <section>
                <div className="mb-2 flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold">Stack trace</h3>
                  {stack && <CopyButton text={stack} label="Copy stack trace" />}
                </div>
                {stack
                  ? <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-[#2E2E2E] p-4 font-mono text-xs leading-relaxed text-[#F7F7F7]">{stack}</pre>
                  : <p className="text-sm text-[#777]">No stack trace recorded for this entry.</p>}
              </section>
              <section>
                <div className="mb-2 flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold">Context</h3>
                  {ctx && <CopyButton text={ctx} label="Copy context" />}
                </div>
                {ctx
                  ? <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-[#F7F7F7] p-4 font-mono text-xs leading-relaxed">{ctx}</pre>
                  : <p className="text-sm text-[#777]">No context recorded for this entry.</p>}
              </section>
              {d && (
                <CopyButton label="Copy full log entry as JSON"
                  text={JSON.stringify(d, null, 2)} />
              )}
            </>
          )}

          <div className="border-t border-[#E5E7EB] pt-4">
            <button type="button" disabled={deleting} onClick={() => onDelete(item)}
              className="inline-flex items-center gap-1.5 rounded-full border border-[#FECACA] bg-white px-4 py-2 text-sm font-semibold text-[#B91C1C] disabled:opacity-50">
              <Trash2 size={15} /> Delete this log entry
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export default function AdminLogs({ businesses }: { businesses: Business[] }) {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(10);
  const [level, setLevel] = useState("");
  const [businessId, setBusinessId] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [includeWarnings, setIncludeWarnings] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const [sourceInput, setSourceInput] = useState("");
  const [search, setSearch] = useState("");
  const [source, setSource] = useState("");
  const [selected, setSelected] = useState<AdminLogItem | null>(null);
  const [msg, setMsg] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => {
    const t = setTimeout(() => { setSearch(searchInput.trim()); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [searchInput]);
  useEffect(() => {
    const t = setTimeout(() => { setSource(sourceInput.trim()); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [sourceInput]);

  const filterParams = useMemo(() => {
    const p = new URLSearchParams();
    if (level) p.set("level", level);
    if (source) p.set("source", source);
    if (businessId) p.set("business_id", businessId);
    if (dateFrom) p.set("date_from", new Date(`${dateFrom}T00:00:00`).toISOString());
    if (dateTo) p.set("date_to", new Date(`${dateTo}T23:59:59.999`).toISOString());
    if (search) p.set("search", search);
    p.set("include_warnings", String(includeWarnings));
    return p;
  }, [level, source, businessId, dateFrom, dateTo, search, includeWarnings]);

  const filtersActive = Boolean(
    level || source || businessId || dateFrom || dateTo || search || includeWarnings);

  const list = useQuery({
    queryKey: ["admin-logs", filterParams.toString(), page, pageSize],
    queryFn: () => {
      const p = new URLSearchParams(filterParams);
      p.set("page", String(page));
      p.set("page_size", String(pageSize));
      return api.get<LogsResponse>(`${BASE}?${p.toString()}`);
    },
    placeholderData: keepPreviousData,
  });

  const settingsQuery = useQuery({
    queryKey: ["admin-log-settings"],
    queryFn: async () => unwrapSettings(await api.get<unknown>(`${BASE}/settings`)),
    retry: false,
  });
  const settings = settingsQuery.data ?? list.data?.settings;

  const total = list.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  useEffect(() => {
    if (list.data && page > totalPages) setPage(totalPages);
  }, [list.data, page, totalPages]);

  const sources = useMemo(
    () => [...new Set((list.data?.items ?? []).map(i => i.source).filter(
      (s): s is string => Boolean(s)))],
    [list.data]);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["admin-logs"] });
    qc.invalidateQueries({ queryKey: ["admin-log-settings"] });
  };

  const deleteOne = useMutation({
    mutationFn: (item: AdminLogItem) =>
      api.del<unknown>(`${BASE}/${encodeURIComponent(item.id)}`),
    onSuccess: (_data, item) => {
      setMsg({ kind: "ok", text: "Log entry deleted." });
      if (selected?.id === item.id) setSelected(null);
      invalidate();
    },
    onError: e => setMsg({ kind: "error", text: errText(e, "Could not delete the log entry.") }),
  });

  const deleteBulk = useMutation({
    mutationFn: (mode: "all" | "filtered") => {
      const p = mode === "all"
        ? new URLSearchParams({ include_warnings: "true" })
        : filterParams;
      return api.del<{ deleted: number }>(`${BASE}?${p.toString()}`);
    },
    onSuccess: data => {
      const n = typeof data?.deleted === "number" ? data.deleted : null;
      setMsg({ kind: "ok", text: n === null ? "Logs deleted." : `Deleted ${n} log ${n === 1 ? "entry" : "entries"}.` });
      setSelected(null);
      setPage(1);
      invalidate();
    },
    onError: e => setMsg({ kind: "error", text: errText(e, "Could not delete logs.") }),
  });

  /* Retention inputs mirror the server until the user edits them. */
  const [retentionInput, setRetentionInput] = useState("");
  const [maxRowsInput, setMaxRowsInput] = useState("");
  const [retentionDirty, setRetentionDirty] = useState(false);
  const [settingsError, setSettingsError] = useState("");
  useEffect(() => {
    if (retentionDirty || !settings) return;
    setRetentionInput(settings.retention_days != null ? String(settings.retention_days) : "");
    setMaxRowsInput(settings.max_rows != null ? String(settings.max_rows) : "");
  }, [settings, retentionDirty]);

  const saveSettings = useMutation({
    mutationFn: (payload: SettingsPayload) => api.put<unknown>(`${BASE}/settings`, payload),
    onSuccess: () => {
      setSettingsError("");
      setMsg({ kind: "ok", text: "Log settings saved." });
      invalidate();
    },
    onError: e => setSettingsError(errText(e, "Could not save log settings.")),
  });

  const settingsPayload = (capture: boolean): SettingsPayload => {
    const payload: SettingsPayload = { capture_warnings: capture };
    if (settings?.retention_days != null) payload.retention_days = settings.retention_days;
    if (settings?.max_rows != null) payload.max_rows = settings.max_rows;
    return payload;
  };

  const saveRetention = () => {
    if (!settings) return;
    const payload: SettingsPayload = { capture_warnings: settings.capture_warnings };
    const parse = (raw: string, label: string): number | null => {
      const n = Number(raw);
      if (!raw.trim() || !Number.isInteger(n) || n < 1) {
        setSettingsError(`${label} must be a whole number of at least 1.`);
        return null;
      }
      return n;
    };
    if (settings.retention_days !== undefined) {
      const n = parse(retentionInput, "Retention days");
      if (n === null) return;
      payload.retention_days = n;
    }
    if (settings.max_rows !== undefined) {
      const n = parse(maxRowsInput, "Maximum rows");
      if (n === null) return;
      payload.max_rows = n;
    }
    setSettingsError("");
    saveSettings.mutate(payload, { onSuccess: () => setRetentionDirty(false) });
  };

  const confirmDeleteOne = (item: AdminLogItem) => {
    const label = item.message.length > 120 ? `${item.message.slice(0, 120)}…` : item.message;
    if (confirm(`Delete this ${item.level} log entry?\n\n"${label}"\n\nThis cannot be undone.`)) {
      deleteOne.mutate(item);
    }
  };

  const clearFilters = () => {
    setLevel(""); setBusinessId(""); setDateFrom(""); setDateTo("");
    setIncludeWarnings(false); setSearchInput(""); setSourceInput("");
    setPage(1);
  };

  const pickLevel = (next: string) => {
    setLevel(next);
    if (next === "warning") setIncludeWarnings(true);
    setPage(1);
  };

  const counts = list.data?.counts;
  const countCards = [
    { label: "Total", value: counts?.total, icon: ScrollText, level: "", cls: "text-[#2E2E2E]" },
    { label: "Critical", value: counts?.critical, icon: OctagonAlert, level: "critical", cls: "text-[#B91C1C]" },
    { label: "Errors", value: counts?.error, icon: AlertCircle, level: "error", cls: "text-[#B91C1C]" },
    { label: "Warnings", value: counts?.warning, icon: AlertTriangle, level: "warning", cls: "text-[#92400E]" },
  ];

  const busy = deleteBulk.isPending || deleteOne.isPending;

  return (
    <div className="space-y-4">
      {msg && (
        <p role="status" className={`rounded-xl px-4 py-3 text-sm ${msg.kind === "ok" ? "bg-[#E3FAF5]" : "bg-[#FEE2E2] text-[#B91C1C]"}`}>
          {msg.text}
        </p>
      )}

      {/* Counts */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {countCards.map(card => (
          <button key={card.label} type="button" onClick={() => pickLevel(card.level)}
            aria-pressed={level === card.level && card.level !== ""}
            className={`card p-4 text-left ${level === card.level && card.level !== "" ? "!border-[#00B14F]" : ""}`}>
            <span className="flex items-center gap-1.5 text-[13px] font-medium text-[#555]">
              <card.icon size={15} className={card.cls} /> {card.label}
            </span>
            <span className="mt-1 block text-[26px] font-semibold tabular-nums leading-tight">
              {list.isPending ? "…" : (card.value ?? "—")}
            </span>
          </button>
        ))}
      </div>

      {/* Capture / retention settings */}
      <section className="card p-5" aria-label="Log capture settings">
        <h2 className="font-semibold">Capture &amp; retention</h2>
        {settings ? (
          <div className="mt-3 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="text-sm font-medium">Capture warnings</p>
                <p className="text-[13px] text-[#777]">
                  Store warning-level entries as well as errors. Existing entries are not removed.
                </p>
              </div>
              <Toggle label="Capture warnings" checked={settings.capture_warnings}
                disabled={saveSettings.isPending}
                onChange={v => saveSettings.mutate(settingsPayload(v))} />
            </div>
            {(settings.retention_days !== undefined || settings.max_rows !== undefined) && (
              <div className="flex flex-wrap items-end gap-3">
                {settings.retention_days !== undefined && (
                  <label className="text-[13px] font-medium">
                    Retention (days)
                    <input type="number" min={1} step={1} inputMode="numeric"
                      className="input mt-1.5 w-36" value={retentionInput}
                      onChange={e => { setRetentionInput(e.target.value); setRetentionDirty(true); }} />
                  </label>
                )}
                {settings.max_rows !== undefined && (
                  <label className="text-[13px] font-medium">
                    Maximum rows
                    <input type="number" min={1} step={1} inputMode="numeric"
                      className="input mt-1.5 w-36" value={maxRowsInput}
                      onChange={e => { setMaxRowsInput(e.target.value); setRetentionDirty(true); }} />
                  </label>
                )}
                <button type="button" className="btn-primary" onClick={saveRetention}
                  disabled={saveSettings.isPending || !retentionDirty}>
                  {saveSettings.isPending ? "Saving…" : "Save retention"}
                </button>
              </div>
            )}
            {settingsError && <p className="text-sm text-[#B91C1C]">{settingsError}</p>}
          </div>
        ) : settingsQuery.isPending ? (
          <div className="mt-3 h-10 animate-pulse rounded-xl bg-[#F0F2F1]" aria-label="Loading log settings" />
        ) : (
          <p className="mt-2 text-sm text-[#B91C1C]">
            Could not load log settings: {errText(settingsQuery.error, "Request failed")}{" "}
            <button type="button" className="font-semibold underline"
              onClick={() => settingsQuery.refetch()}>Retry</button>
          </p>
        )}
      </section>

      {/* Filters */}
      <section className="card p-5" aria-label="Log filters">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <label className="text-[13px] font-medium sm:col-span-2">
            Search
            <span className="relative mt-1.5 block">
              <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#777]" />
              <input className="input !pl-9" type="search" value={searchInput}
                placeholder="Message, exception, path…" aria-label="Search logs"
                onChange={e => setSearchInput(e.target.value)} />
            </span>
          </label>
          <label className="text-[13px] font-medium">
            Level
            <select className="input mt-1.5" value={level} aria-label="Filter by level"
              onChange={e => pickLevel(e.target.value)}>
              <option value="">All levels</option>
              <option value="critical">Critical</option>
              <option value="error">Error</option>
              <option value="warning">Warning</option>
            </select>
          </label>
          <label className="text-[13px] font-medium">
            Source
            <input className="input mt-1.5" value={sourceInput} list="admin-log-sources"
              placeholder="All sources" aria-label="Filter by source"
              onChange={e => setSourceInput(e.target.value)} />
            <datalist id="admin-log-sources">
              {sources.map(s => <option key={s} value={s} />)}
            </datalist>
          </label>
          <label className="text-[13px] font-medium">
            Business
            <select className="input mt-1.5" value={businessId} aria-label="Filter by business"
              onChange={e => { setBusinessId(e.target.value); setPage(1); }}>
              <option value="">All businesses</option>
              {businesses.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
          </label>
          <label className="text-[13px] font-medium">
            From
            <input type="date" className="input mt-1.5" value={dateFrom} max={dateTo || undefined}
              aria-label="Logs from date"
              onChange={e => { setDateFrom(e.target.value); setPage(1); }} />
          </label>
          <label className="text-[13px] font-medium">
            To
            <input type="date" className="input mt-1.5" value={dateTo} min={dateFrom || undefined}
              aria-label="Logs to date"
              onChange={e => { setDateTo(e.target.value); setPage(1); }} />
          </label>
          <div className="flex items-center justify-between gap-3 self-end pb-1">
            <span className="text-[13px] font-medium">Show warnings</span>
            <Toggle label="Show warnings" checked={includeWarnings}
              onChange={v => {
                setIncludeWarnings(v);
                if (!v && level === "warning") setLevel("");
                setPage(1);
              }} />
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <button type="button" className="btn-ghost inline-flex items-center gap-1.5 text-sm"
            onClick={() => { list.refetch(); settingsQuery.refetch(); }}
            disabled={list.isFetching}>
            <RefreshCw size={15} className={list.isFetching ? "animate-spin" : ""} /> Refresh
          </button>
          {filtersActive && (
            <button type="button" className="btn-ghost inline-flex items-center gap-1.5 text-sm"
              onClick={clearFilters}>
              <FilterX size={15} /> Clear filters
            </button>
          )}
          <span className="flex-1" />
          {filtersActive && (
            <button type="button" disabled={busy || total === 0}
              className="inline-flex items-center gap-1.5 rounded-full border border-[#FECACA] bg-white px-4 py-2 text-sm font-semibold text-[#B91C1C] disabled:opacity-50"
              onClick={() => {
                if (confirm(`Delete ${total} log ${total === 1 ? "entry" : "entries"} matching the current filters? This cannot be undone.`)) {
                  deleteBulk.mutate("filtered");
                }
              }}>
              <Trash2 size={15} /> Delete filtered
            </button>
          )}
          <button type="button" disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-full bg-[#DC2626] px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
            onClick={() => {
              if (confirm("Delete ALL admin logs — critical, errors and warnings — across every business? This cannot be undone.")) {
                deleteBulk.mutate("all");
              }
            }}>
            <Trash2 size={15} /> Delete all logs
          </button>
        </div>
      </section>

      {/* Table / states */}
      <section className="card overflow-hidden" aria-label="Admin logs">
        {list.isError && !list.data ? (
          <div className="p-8 text-center">
            <AlertCircle size={32} className="mx-auto text-[#B91C1C]" />
            <p className="mt-3 font-semibold">
              {errorStatus(list.error) === 403
                ? "You do not have permission to view admin logs."
                : "Could not load admin logs."}
            </p>
            <p className="mt-1 text-sm text-[#777]">{errText(list.error, "Request failed")}</p>
            <button type="button" className="btn-primary mt-4" onClick={() => list.refetch()}>
              Retry
            </button>
          </div>
        ) : list.isPending ? (
          <div className="space-y-2 p-5" aria-label="Loading logs">
            {[0, 1, 2, 3, 4].map(i => (
              <div key={i} className="h-11 animate-pulse rounded-xl bg-[#F0F2F1]" />
            ))}
          </div>
        ) : (
          <>
            {list.isError && (
              <p className="border-b border-[#E5E7EB] bg-[#FEE2E2] px-5 py-3 text-sm text-[#B91C1C]">
                Refresh failed: {errText(list.error, "Request failed")}{" "}
                <button type="button" className="font-semibold underline"
                  onClick={() => list.refetch()}>Retry</button>
              </p>
            )}
            {(list.data?.items.length ?? 0) === 0 ? (
              <div className="p-8 text-center">
                <ScrollText size={32} className="mx-auto text-[#777]" />
                <p className="mt-3 font-semibold">
                  {filtersActive ? "No logs match these filters" : "No log entries yet"}
                </p>
                <p className="mt-1 text-sm text-[#777]">
                  {filtersActive
                    ? "Try a wider date range, or clear the filters."
                    : includeWarnings
                      ? "Errors and warnings will appear here when they happen."
                      : "Errors will appear here when they happen. Turn on “Show warnings” to include warnings."}
                </p>
                {filtersActive && (
                  <button type="button" className="btn-ghost mt-4 text-sm" onClick={clearFilters}>
                    Clear filters
                  </button>
                )}
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[900px] text-left text-[13px]">
                  <thead>
                    <tr className="border-b border-[#E5E7EB] text-xs font-semibold uppercase tracking-wide text-[#777]">
                      <th className="px-4 py-3">Time</th>
                      <th className="px-4 py-3">Level</th>
                      <th className="px-4 py-3">Source</th>
                      <th className="px-4 py-3">Message</th>
                      <th className="px-4 py-3">Path</th>
                      <th className="px-4 py-3">Business</th>
                      <th className="px-4 py-3">User</th>
                      <th className="px-4 py-3 text-right">Count</th>
                      <th className="px-4 py-3"><span className="sr-only">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E5E7EB]">
                    {list.data?.items.map(item => (
                      <tr key={item.id} className="align-top hover:bg-[#F7FAF8]">
                        <td className="whitespace-nowrap px-4 py-3 tabular-nums"
                          title={`First seen ${fmtTime(item.first_seen_at ?? item.created_at)}`}>
                          {fmtTime(item.last_seen_at ?? item.created_at)}
                        </td>
                        <td className="px-4 py-3">
                          <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-semibold capitalize ${levelBadge(item.level)}`}>
                            {item.level}
                          </span>
                        </td>
                        <td className="px-4 py-3">{item.source || "—"}</td>
                        <td className="max-w-[320px] px-4 py-3">
                          <button type="button" onClick={() => setSelected(item)}
                            className="break-words text-left font-medium hover:text-[#007A38]">
                            {item.message}
                          </button>
                          {item.exception_type && (
                            <span className="block break-words text-xs text-[#777]">{item.exception_type}</span>
                          )}
                        </td>
                        <td className="max-w-[220px] break-all px-4 py-3 font-mono text-xs">
                          {[item.method, item.path].filter(Boolean).join(" ") || "—"}
                          {item.status_code != null && (
                            <span className="block font-sans text-xs text-[#777]">HTTP {item.status_code}</span>
                          )}
                        </td>
                        <td className="px-4 py-3">{item.business_name || "—"}</td>
                        <td className="px-4 py-3">{item.user_name || "—"}</td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          {item.occurrence_count > 1
                            ? <span className="rounded-full bg-[#F0F2F1] px-2 py-0.5 text-xs font-semibold">×{item.occurrence_count}</span>
                            : "1"}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-right">
                          <button type="button" onClick={() => setSelected(item)}
                            aria-label={`View log detail: ${item.message}`}
                            className="btn-ghost !px-2.5 !py-1.5"><ChevronRight size={15} /></button>{" "}
                          <button type="button" disabled={busy}
                            onClick={() => confirmDeleteOne(item)}
                            aria-label={`Delete log entry: ${item.message}`}
                            className="btn-ghost !px-2.5 !py-1.5 text-[#B91C1C] disabled:opacity-50">
                            <Trash2 size={15} />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {/* Pagination */}
            <div className="flex flex-wrap items-center gap-3 border-t border-[#E5E7EB] px-4 py-3 text-sm">
              <span className="tabular-nums text-[#555]">
                {total === 0
                  ? "0 logs"
                  : `Showing ${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, total)} of ${total} logs`}
              </span>
              <span className="flex-1" />
              <label className="flex items-center gap-2 text-[13px] font-medium">
                Per page
                <select className="rounded-full border border-[#E5E7EB] bg-white px-2.5 py-1.5"
                  value={pageSize} aria-label="Logs per page"
                  onChange={e => { setPageSize(Number(e.target.value) as PageSize); setPage(1); }}>
                  {[10, 50, 100].map(n => <option key={n} value={n}>{n}</option>)}
                </select>
              </label>
              <button type="button" className="btn-ghost inline-flex items-center gap-1 text-sm disabled:opacity-50"
                disabled={page <= 1 || list.isFetching}
                onClick={() => setPage(p => Math.max(1, p - 1))}>
                <ChevronLeft size={15} /> Previous
              </button>
              <span className="tabular-nums">Page {page} of {totalPages}</span>
              <button type="button" className="btn-ghost inline-flex items-center gap-1 text-sm disabled:opacity-50"
                disabled={page >= totalPages || list.isFetching}
                onClick={() => setPage(p => Math.min(totalPages, p + 1))}>
                Next <ChevronRight size={15} />
              </button>
            </div>
          </>
        )}
      </section>

      {selected && (
        <DetailDrawer item={selected} onClose={() => setSelected(null)}
          onDelete={confirmDeleteOne} deleting={deleteOne.isPending} />
      )}
    </div>
  );
}
