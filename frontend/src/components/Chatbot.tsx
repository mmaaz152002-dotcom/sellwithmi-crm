import { SkeletonBlock } from "./PageLoading";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, Bot, Building2, Check, CheckCircle2, ChevronDown,
  ExternalLink, History, Loader2, MessageSquarePlus, Send, ShieldAlert,
  Sparkles, Wrench, X, XCircle,
} from "lucide-react";
import { api, refreshSession, type ApiError } from "../lib/api";
import {
  createSseParser, formatDuration, friendlyToolName, summarizePreview,
} from "../lib/chat";
import {
  ActivityLine, ChatBubble, Markdown, type ActivityStep,
} from "./chatShared";

/**
 * In-CRM chatbot panel. Parent mounts it as a page or drawer; it owns its
 * header, conversation history, message thread and composer. It acts only
 * in the given business, as the signed-in user, over the same tool
 * registry as external MCP. Confirm/admin-only tool calls pause as a
 * pending confirmation the user approves or rejects here.
 *
 * Sends stream over SSE (…/chat/stream, …/chat/confirm/stream) so the
 * thread shows live stages + tool steps; if the stream fails before any
 * SSE event arrives the plain endpoints are used as fallback — once an
 * event/tool step was received the turn is never replayed (it may
 * already have run tools). The raw stream fetch refreshes the session
 * once on 401 and retries, like the api client. In-flight send/confirm
 * are tagged with their businessId; responses landing after a business
 * switch are dropped instead of polluting the new business's thread.
 */

type ToolCallResult = {
  tool: string; success: boolean; error_code?: string | null;
  duration_ms?: number | null; summary?: string | null;
};
type PendingConfirmation = {
  id: string; tool: string; args_summary?: unknown; preview?: unknown;
  approval_tier?: string | null; expires_at?: string | null;
};
type ChatMessage = {
  id: string; role: string; content: string;
  tool_calls?: unknown; model?: string | null;
  total_tokens?: number | null; cost_microusd?: number | null;
  created_at?: string | null;
  /** Tool results from the turn that produced this message (live only). */
  results?: ToolCallResult[];
  usage?: { model?: string | null; total_tokens?: number | null; cost_microusd?: number | null };
};
type ChatResponse = {
  conversation_id: string; status: string; message: ChatMessage;
  pending_confirmation: PendingConfirmation | null;
  tool_calls?: ToolCallResult[];
  usage?: { model?: string | null; total_tokens?: number; cost_microusd?: number };
};
type Conversation = {
  id: string; title?: string | null; status?: string | null;
  updated_at?: string | null; pending_confirmation?: PendingConfirmation | null;
};
type Activity = { label: string; steps: ActivityStep[] };

const SUGGESTIONS = [
  "Summarize my pipeline: how many open deals per stage and their total value?",
  "Which deals need a next action this week?",
  "Show recent contacts and anything that needs attention.",
  "What revenue did we collect this month?",
];
const FOLLOW_UPS = [
  "Break that down by stage",
  "What needs attention first?",
  "Show me the numbers behind that",
];

const errText = (e: unknown) => (e instanceof Error ? e.message : "Request failed");
const errStatus = (e: unknown) =>
  e instanceof Error && "status" in e ? (e as ApiError).status : null;
const fmtCost = (micro?: number | null) =>
  micro == null ? null : `$${(micro / 1e6).toFixed(micro !== 0 && Math.abs(micro) < 10000 ? 4 : 2)}`;
const fmtTime = (v?: string | null) => {
  if (!v) return "";
  const d = new Date(v);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
};
const asRecord = (v: unknown): Record<string, unknown> | null =>
  v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
const argsText = (v: unknown): string | null => {
  if (v == null) return null;
  if (typeof v === "string") return v.trim() ? v : null;
  try {
    const s = JSON.stringify(v, null, 2);
    return s === "{}" || s === "[]" ? null : s;
  } catch {
    return null;
  }
};

/** Defensive link extraction: any {url|link|href} field in a tool result. */
type FoundLink = { url: string; label: string };
function extractLinks(value: unknown, out: FoundLink[] = [], depth = 0): FoundLink[] {
  if (depth > 6 || out.length >= 12 || value == null) return out;
  if (Array.isArray(value)) {
    for (const item of value) extractLinks(item, out, depth + 1);
    return out;
  }
  const rec = asRecord(value);
  if (!rec) return out;
  for (const key of ["url", "link", "href", "deep_link"]) {
    const raw = rec[key];
    if (typeof raw === "string" && (/^https?:\/\//.test(raw) || raw.startsWith("/"))) {
      const label =
        (typeof rec.title === "string" && rec.title) ||
        (typeof rec.name === "string" && rec.name) ||
        (typeof rec.label === "string" && rec.label) ||
        raw;
      if (!out.some(l => l.url === raw)) out.push({ url: raw, label });
    }
  }
  for (const v of Object.values(rec)) extractLinks(v, out, depth + 1);
  return out;
}

function parseMaybeJson(text: string): unknown {
  try { return JSON.parse(text); } catch { return null; }
}

function LinkChips({ links }: { links: FoundLink[] }) {
  if (links.length === 0) return null;
  return (
    <span className="mt-2 flex flex-wrap gap-1.5">
      {links.map(l => (
        <a key={l.url} href={l.url}
          {...(l.url.startsWith("http") ? { target: "_blank", rel: "noreferrer" } : {})}
          className="inline-flex max-w-full items-center gap-1 rounded-full bg-[#E3FAF5] px-2.5 py-1 text-xs font-semibold text-[#007A38] hover:bg-[#CFF5E7]">
          <ExternalLink size={12} className="shrink-0" />
          <span className="truncate">{l.label}</span>
        </a>
      ))}
    </span>
  );
}

type ToolRow = {
  name: string; success: boolean | null; error: string | null;
  args: string | null; durationMs: number | null; summary: string | null;
};

function toolRows(message: ChatMessage): ToolRow[] {
  const calls = Array.isArray(message.tool_calls) ? message.tool_calls : [];
  const callArgs = calls.map(c => {
    const rec = asRecord(c);
    const fn = asRecord(rec?.function);
    return {
      name: (typeof rec?.name === "string" && rec.name)
        || (typeof fn?.name === "string" && fn.name)
        || (typeof rec?.tool === "string" && rec.tool) || "tool",
      args: argsText(rec?.arguments ?? fn?.arguments ?? rec?.args_summary ?? rec?.args),
      success: typeof rec?.success === "boolean" ? rec.success : null,
      error: typeof rec?.error_code === "string" ? rec.error_code : null,
      durationMs: typeof rec?.duration_ms === "number" ? rec.duration_ms : null,
      summary: typeof rec?.summary === "string" ? rec.summary : null,
    };
  });
  const results = message.results ?? [];
  if (results.length === 0) return callArgs;
  return results.map((r, i) => {
    const match = callArgs[i]?.name === r.tool ? callArgs[i]
      : callArgs.find(c => c.name === r.tool);
    return {
      name: r.tool, success: r.success, error: r.error_code ?? null,
      args: match?.args ?? null,
      durationMs: r.duration_ms ?? match?.durationMs ?? null,
      summary: r.summary ?? match?.summary ?? null,
    };
  });
}

/** Collapsible tool cards: friendly name, status, duration, summary;
 *  raw args stay collapsed inside. */
function ToolCards({ message }: { message: ChatMessage }) {
  const rows = toolRows(message);
  if (rows.length === 0) return null;
  return (
    <span className="mt-2 block space-y-1.5">
      {rows.map((r, i) => (
        <details key={i} className={`group rounded-xl border px-3 py-2 text-[13px] ${
          r.success === false
            ? "border-[#FECACA] bg-[#FEF2F2]"
            : "border-[#E5E7EB] bg-white"}`}>
          <summary className="flex cursor-pointer list-none items-center gap-2 [&::-webkit-details-marker]:hidden">
            <Wrench size={14} className="shrink-0 text-[#777]" />
            <span className="min-w-0 flex-1 truncate font-medium">
              {friendlyToolName(r.name)}
            </span>
            {formatDuration(r.durationMs) && (
              <span className="shrink-0 tabular-nums text-xs text-[#777]">
                {formatDuration(r.durationMs)}
              </span>
            )}
            {r.success === true && <CheckCircle2 size={15} className="shrink-0 text-[#00B14F]" />}
            {r.success === false && <XCircle size={15} className="shrink-0 text-[#DC2626]" />}
            <ChevronDown size={14}
              className="shrink-0 text-[#777] transition-transform group-open:rotate-180" />
          </summary>
          <span className="mt-1.5 block space-y-1 pl-6">
            {r.summary && <span className="block text-[#555]">{r.summary}</span>}
            {r.error && <span className="block text-xs text-[#B91C1C]">{r.error}</span>}
            <span className="block font-mono text-xs text-[#777]">{r.name}</span>
            {r.args && (
              <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-[#F7F7F7] px-2.5 py-2 font-mono text-xs text-[#555]">
                {r.args}
              </pre>
            )}
          </span>
        </details>
      ))}
    </span>
  );
}

/** A stream failure the plain endpoint may recover from (transport/HTTP
 *  before any final), vs a definitive server error event. */
class StreamFailure extends Error {
  status: number | null;
  receivedAny: boolean;
  definitive: boolean;
  constructor(message: string, opts: {
    status?: number | null; receivedAny?: boolean; definitive?: boolean;
  } = {}) {
    super(message);
    this.status = opts.status ?? null;
    this.receivedAny = opts.receivedAny ?? false;
    this.definitive = opts.definitive ?? false;
  }
}

const STAGE_LABELS: Record<string, string> = {
  thinking: "Thinking",
  selecting_tool: "Choosing a tool",
  running_tool: "Running tool",
  waiting_approval: "Waiting for your approval",
  writing: "Writing answer",
};

export default function Chatbot({ businessId, businessName }: {
  businessId?: string | null; businessName?: string;
}) {
  const qc = useQueryClient();
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [pending, setPending] = useState<PendingConfirmation | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<{ text: string; status: number | null } | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [activity, setActivity] = useState<Activity | null>(null);
  const threadRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  // Latest business, readable from async callbacks: an in-flight
  // send/confirm tagged with another businessId is stale and dropped.
  const businessIdRef = useRef(businessId);
  businessIdRef.current = businessId;
  const isCurrent = (tagged: string | null | undefined) =>
    tagged != null && tagged === businessIdRef.current;

  // Reset everything when the business context changes.
  useEffect(() => {
    setConversationId(null); setMessages([]); setPending(null);
    setDraft(""); setError(null); setActivity(null);
  }, [businessId]);

  useEffect(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, pending, activity]);

  const conversations = useQuery({
    queryKey: ["chat-conversations", businessId],
    enabled: !!businessId,
    queryFn: async () => {
      const data = await api.get<unknown>(
        `/api/v1/businesses/${businessId}/chat/conversations`);
      const rec = asRecord(data);
      const items = Array.isArray(rec?.items) ? rec.items
        : Array.isArray(data) ? data : [];
      return items.filter((i): i is Conversation =>
        !!asRecord(i) && typeof asRecord(i)?.id === "string");
    },
  });

  const loadConversation = useMutation({
    mutationFn: async (cid: string) => {
      const data = await api.get<unknown>(
        `/api/v1/businesses/${businessId}/chat/conversations/${cid}`);
      const rec = asRecord(data);
      const raw = Array.isArray(rec?.messages) ? rec.messages
        : Array.isArray(rec?.items) ? rec.items
        : Array.isArray(data) ? data : [];
      const msgs = raw.filter((m): m is ChatMessage =>
        !!asRecord(m) && typeof asRecord(m)?.role === "string");
      const pend = asRecord(rec?.pending_confirmation);
      return {
        cid, msgs,
        pending: pend && typeof pend.id === "string"
          ? (pend as unknown as PendingConfirmation) : null,
      };
    },
    onSuccess: ({ cid, msgs, pending: p }) => {
      setConversationId(cid); setMessages(msgs); setPending(p); setError(null);
      setHistoryOpen(false);
    },
    onError: e => setError({ text: errText(e), status: errStatus(e) }),
  });

  const applyResponse = (res: ChatResponse, taggedBusinessId: string) => {
    if (!isCurrent(taggedBusinessId)) return;
    setConversationId(res.conversation_id);
    setPending(res.pending_confirmation ?? null);
    setMessages(prev => {
      const msg: ChatMessage = {
        ...res.message,
        created_at: res.message.created_at ?? new Date().toISOString(),
        results: res.tool_calls ?? [],
        usage: res.usage,
      };
      // The server message may already be the last local one (confirm flow).
      return prev.some(m => m.id === msg.id)
        ? prev.map(m => (m.id === msg.id ? msg : m))
        : [...prev, msg];
    });
    void qc.invalidateQueries(
      { queryKey: ["chat-conversations", taggedBusinessId] });
  };

  /** Consume one SSE chat turn, mirroring stages/tool steps into activity. */
  const streamTurn = async (
    path: string, body: unknown, taggedBusinessId: string,
  ): Promise<ChatResponse> => {
    if (isCurrent(taggedBusinessId)) {
      setActivity({ label: "Thinking", steps: [] });
    }
    let receivedAny = false;
    const postStream = () => fetch(path, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        Accept: "text/event-stream",
      },
      body: JSON.stringify(body),
    });
    let res: Response;
    try {
      res = await postStream();
      if (res.status === 401) {
        // Raw fetch bypasses the api client's refresh: an expired
        // access token (30 min) must not kill the chat. Refresh once
        // (single-flight in lib/api) and retry the stream POST once.
        // A failed refresh surfaces the original 401 below.
        try {
          await refreshSession();
          void res.body?.cancel().catch(() => undefined);
          res = await postStream();
        } catch { /* keep the original 401 response */ }
      }
    } catch {
      throw new StreamFailure("Connection interrupted");
    }
    if (!res.ok || !res.body) {
      const data: unknown = await res.json().catch(() => ({}));
      const rec = asRecord(data);
      const detail = asRecord(rec?.detail);
      const message = (typeof detail?.message === "string" && detail.message)
        || (typeof rec?.detail === "string" && rec.detail)
        || (typeof rec?.message === "string" && rec.message)
        || `Request failed (${res.status})`;
      throw new StreamFailure(message, { status: res.status });
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    const parser = createSseParser();
    let final: ChatResponse | null = null;

    const handle = (data: string) => {
      const ev = asRecord(parseMaybeJson(data));
      if (!ev || typeof ev.type !== "string") return;
      receivedAny = true;
      if (ev.type === "status") {
        const stage = typeof ev.stage === "string" ? ev.stage : "";
        const tool = typeof ev.tool === "string" ? ev.tool : null;
        const label = (typeof ev.label === "string" && ev.label.trim())
          || (tool && stage === "running_tool"
            ? `Running ${friendlyToolName(tool)}`
            : STAGE_LABELS[stage] ?? "Working");
        if (!isCurrent(taggedBusinessId)) return;
        setActivity(prev => {
          const steps = [...(prev?.steps ?? [])];
          if (tool && stage === "running_tool"
            && !steps.some(s => s.tool === tool && s.state === "running")) {
            steps.push({ tool, state: "running" });
          }
          return { label, steps };
        });
      } else if (ev.type === "tool_result" && typeof ev.tool === "string") {
        const tool = ev.tool;
        const step: ActivityStep = {
          tool,
          state: ev.success === false ? "failed" : "done",
          durationMs: typeof ev.duration_ms === "number" ? ev.duration_ms : null,
          summary: typeof ev.summary === "string" ? ev.summary : null,
          errorCode: typeof ev.error_code === "string" ? ev.error_code : null,
        };
        if (!isCurrent(taggedBusinessId)) return;
        setActivity(prev => {
          const steps = [...(prev?.steps ?? [])];
          const idx = steps.map(s => s.tool).lastIndexOf(tool);
          if (idx >= 0 && steps[idx].state === "running") steps[idx] = step;
          else steps.push(step);
          return { label: prev?.label ?? "Working", steps };
        });
      } else if (ev.type === "final") {
        final = ev.response as ChatResponse;
      } else if (ev.type === "error") {
        throw new StreamFailure(
          typeof ev.message === "string" ? ev.message : "The assistant hit an error",
          {
            status: typeof ev.status === "number" ? ev.status : null,
            receivedAny: true, definitive: true,
          });
      }
    };

    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        for (const frame of parser.feed(decoder.decode(value, { stream: true }))) {
          handle(frame.data);
        }
        if (final) break;
      }
      if (!final) {
        for (const frame of parser.flush()) handle(frame.data);
      }
    } catch (e) {
      if (e instanceof StreamFailure) throw e;
      throw new StreamFailure("Connection interrupted", { receivedAny });
    } finally {
      void reader.cancel().catch(() => undefined);
    }
    if (!final) {
      throw new StreamFailure("The stream ended before an answer arrived",
        { receivedAny });
    }
    return final;
  };

  /** Stream first; fall back to the plain endpoint only when the stream
   *  fails before ANY SSE event/tool activity arrived. After the first
   *  event the turn may already have run tools (send) or executed the
   *  approval (confirm), so replaying via the plain endpoint could
   *  duplicate it — replaySafe turns false at that point. */
  const chatTurn = async (
    taggedBusinessId: string, streamPath: string, plainPath: string,
    body: unknown,
  ): Promise<ChatResponse> => {
    try {
      return await streamTurn(streamPath, body, taggedBusinessId);
    } catch (e) {
      const failure = e instanceof StreamFailure ? e : null;
      const replaySafe = !failure?.receivedAny;
      if (failure?.definitive || !replaySafe) throw e;
      if (isCurrent(taggedBusinessId)) {
        setActivity(prev => ({
          label: "Still working", steps: prev?.steps ?? [],
        }));
      }
      return api.post<ChatResponse>(plainPath, body);
    }
  };

  const send = useMutation({
    mutationFn: (vars: { text: string; businessId: string;
                          conversationId: string | null }) => {
      const body = {
        message: vars.text,
        ...(vars.conversationId
          ? { conversation_id: vars.conversationId } : {}),
      };
      return chatTurn(
        vars.businessId,
        `/api/v1/businesses/${vars.businessId}/chat/stream`,
        `/api/v1/businesses/${vars.businessId}/chat`, body);
    },
    onSuccess: (res, vars) => {
      if (!isCurrent(vars.businessId)) return;  // switched meanwhile
      setError(null); applyResponse(res, vars.businessId);
    },
    onError: (e, vars) => {
      if (!isCurrent(vars.businessId)) return;
      // Restore the draft and drop the optimistic bubble so nothing looks sent.
      setDraft(vars.text);
      setMessages(prev => prev.filter(m => !m.id.startsWith("local-")));
      setError({ text: errText(e), status: errStatus(e) });
    },
    onSettled: (_data, _e, vars) => {
      if (isCurrent(vars.businessId)) setActivity(null);
    },
  });

  const confirm = useMutation({
    mutationFn: (vars: { approve: boolean; businessId: string;
                          pendingId: string | undefined;
                          conversationId: string | null }) => {
      const body = {
        id: vars.pendingId, approve: vars.approve,
        ...(vars.conversationId
          ? { conversation_id: vars.conversationId } : {}),
      };
      return chatTurn(
        vars.businessId,
        `/api/v1/businesses/${vars.businessId}/chat/confirm/stream`,
        `/api/v1/businesses/${vars.businessId}/chat/confirm`, body);
    },
    onSuccess: (res, vars) => {
      if (!isCurrent(vars.businessId)) return;
      setError(null); applyResponse(res, vars.businessId);
    },
    onError: (e, vars) => {
      if (!isCurrent(vars.businessId)) return;
      setError({ text: errText(e), status: errStatus(e) });
    },
    onSettled: (_data, _e, vars) => {
      if (isCurrent(vars.businessId)) setActivity(null);
    },
  });

  const busy = send.isPending || confirm.isPending || loadConversation.isPending;

  const submit = (raw: string) => {
    const text = raw.trim();
    if (!text || busy || !businessId || pending) return;
    setDraft("");
    setError(null);
    setMessages(prev => [...prev, {
      id: `local-${Date.now()}`, role: "user", content: text,
      created_at: new Date().toISOString(),
    }]);
    send.mutate({ text, businessId, conversationId });
  };

  const newChat = () => {
    setConversationId(null); setMessages([]); setPending(null);
    setDraft(""); setError(null); setHistoryOpen(false);
    composerRef.current?.focus();
  };

  if (!businessId) {
    return (
      <div className="card flex min-h-[420px] flex-col items-center justify-center p-8 text-center">
        <span className="flex h-14 w-14 items-center justify-center rounded-full bg-[#E3FAF5] text-[#00B14F]">
          <Building2 size={26} />
        </span>
        <h2 className="mt-4 text-lg font-semibold">Select a business first</h2>
        <p className="mt-1 max-w-sm text-sm text-[#555]">
          The assistant works inside one business at a time, with your
          permissions there. Pick a business in the switcher, then come back
          to chat about its contacts, deals and revenue.
        </p>
      </div>
    );
  }

  const historyList = (
    <>
      <button type="button" onClick={newChat} disabled={busy}
        className="btn-primary inline-flex w-full items-center justify-center gap-2 disabled:opacity-50">
        <MessageSquarePlus size={16} /> New chat
      </button>
      <div className="mt-3 min-h-0 flex-1 space-y-1 overflow-y-auto">
        {conversations.isPending ? (
          <div className="space-y-2 px-1 py-2" role="status" aria-busy="true"
              aria-label="Loading history">
            {[0, 1, 2, 3].map(i =>
              <SkeletonBlock key={i} className="h-10 w-full" />)}
          </div>
        ) : conversations.isError ? (
          <div className="rounded-xl bg-[#FEE2E2] px-3 py-2.5 text-[13px] text-[#B91C1C]">
            {errText(conversations.error)}
            <button type="button" className="ml-2 font-semibold underline"
              onClick={() => void conversations.refetch()}>Retry</button>
          </div>
        ) : (conversations.data ?? []).length === 0 ? (
          <p className="px-2 py-3 text-sm text-[#777]">
            No conversations yet. Ask something to start one.
          </p>
        ) : (
          conversations.data!.map(c => (
            <button key={c.id} type="button" disabled={busy}
              onClick={() => loadConversation.mutate(c.id)}
              aria-current={c.id === conversationId || undefined}
              className={`block w-full rounded-xl px-3 py-2.5 text-left transition-colors disabled:opacity-50 ${
                c.id === conversationId ? "bg-[#E3FAF5]" : "hover:bg-[#F7FAF8]"}`}>
              <span className="block truncate text-sm font-medium">
                {c.title?.trim() || "Untitled conversation"}
              </span>
              <span className="mt-0.5 flex items-center gap-2 text-xs text-[#777]">
                {fmtTime(c.updated_at)}
                {(c.status === "pending_confirmation" || c.pending_confirmation) && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-[#FEF3C7] px-1.5 py-0.5 font-semibold text-[#92400E]">
                    <ShieldAlert size={11} /> Needs approval
                  </span>
                )}
              </span>
            </button>
          ))
        )}
      </div>
    </>
  );

  const lastMessage = messages[messages.length - 1];
  const showFollowUps = !busy && !pending && lastMessage
    && lastMessage.role !== "user" && lastMessage.role !== "tool";
  const pendingPreview = pending
    ? summarizePreview(pending.preview ?? pending.args_summary) : null;

  return (
    <div className="card flex h-full min-h-[560px] overflow-hidden">
      {/* history sidebar (desktop) */}
      <aside className="hidden w-64 shrink-0 flex-col border-r border-[#E5E7EB] p-3 md:flex"
        aria-label="Conversation history">
        {historyList}
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* header */}
        <header className="flex items-center gap-3 border-b border-[#E5E7EB] px-4 py-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[#2E2E2E] text-white">
            <Bot size={20} />
          </span>
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-[15px] font-semibold">CRM assistant</h2>
            <p className="truncate text-[13px] text-[#777]">
              {businessName ? `${businessName} · ` : ""}Answers from your CRM data,
              acts only with your permissions
            </p>
          </div>
          <button type="button" className="btn-ghost inline-flex items-center gap-1.5 md:hidden"
            aria-expanded={historyOpen} onClick={() => setHistoryOpen(o => !o)}>
            <History size={15} /> History
          </button>
          <button type="button" className="btn-ghost hidden items-center gap-1.5 md:inline-flex"
            onClick={newChat} disabled={busy}>
            <MessageSquarePlus size={15} /> New chat
          </button>
        </header>

        {/* history (mobile) */}
        {historyOpen && (
          <div className="flex max-h-72 flex-col border-b border-[#E5E7EB] p-3 md:hidden">
            {historyList}
          </div>
        )}

        {/* thread */}
        <div ref={threadRef} className="min-h-0 flex-1 overflow-y-auto px-4 py-4"
          aria-live="polite" aria-label="Chat messages">
          {loadConversation.isPending ? (
            <div className="space-y-3" role="status" aria-busy="true"
                aria-label="Loading conversation">
              <SkeletonBlock className="h-14 w-2/3 rounded-2xl" />
              <SkeletonBlock className="h-14 w-1/2 rounded-2xl ml-auto" />
              <SkeletonBlock className="h-20 w-3/4 rounded-2xl" />
            </div>
          ) : messages.length === 0 && !activity ? (
            <div className="mx-auto max-w-lg pt-6 text-center">
              <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[#E3FAF5] text-[#00B14F]">
                <Sparkles size={22} />
              </span>
              <h3 className="mt-3 text-base font-semibold">
                Ask about {businessName ?? "this business"}
              </h3>
              <p className="mt-1 text-sm text-[#555]">
                I use the enabled CRM tools and show every tool call. Anything
                that changes data asks for your approval first when its tier
                requires it.
              </p>
              <div className="mt-4 flex flex-col gap-2">
                {SUGGESTIONS.map(s => (
                  <button key={s} type="button" disabled={busy}
                    onClick={() => submit(s)}
                    className="rounded-2xl border border-[#E5E7EB] px-4 py-2.5 text-left text-sm transition-colors hover:border-[#00B14F] hover:bg-[#F7FAF8] disabled:opacity-50">
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-4">
              {messages.map(m => {
                if (m.role === "tool") {
                  const parsed = parseMaybeJson(m.content);
                  const links = extractLinks(parsed);
                  const rec = asRecord(parsed);
                  const errRec = asRecord(rec?.error);
                  if (links.length === 0 && !errRec) return null;
                  return (
                    <div key={m.id} className="pl-11">
                      {errRec && (
                        <p className="inline-flex items-center gap-1.5 rounded-full bg-[#FEE2E2] px-2.5 py-1 text-xs font-semibold text-[#B91C1C]">
                          <XCircle size={12} />
                          {typeof errRec.code === "string" ? errRec.code : "Tool error"}
                        </p>
                      )}
                      <LinkChips links={links} />
                    </div>
                  );
                }
                const isUser = m.role === "user";
                const model = m.usage?.model ?? m.model;
                const tokens = m.usage?.total_tokens ?? m.total_tokens;
                const cost = fmtCost(m.usage?.cost_microusd ?? m.cost_microusd);
                const footer = !isUser && (model || tokens != null || cost)
                  ? [model,
                      tokens != null ? `${tokens.toLocaleString("en-US")} tokens` : null,
                      cost].filter(Boolean).join(" · ")
                  : undefined;
                return (
                  <ChatBubble key={m.id} role={isUser ? "user" : "assistant"}
                    at={m.created_at} footer={footer}>
                    {isUser ? (
                      <p className="whitespace-pre-wrap break-words text-sm leading-6">
                        {m.content}
                      </p>
                    ) : (
                      <>
                        {m.content.trim()
                          ? <Markdown text={m.content} />
                          : <p className="text-sm italic text-[#777]">Working with tools…</p>}
                        <ToolCards message={m} />
                        <LinkChips links={extractLinks(m.tool_calls)} />
                      </>
                    )}
                  </ChatBubble>
                );
              })}

              {activity && (
                <ActivityLine label={activity.label} steps={activity.steps} />
              )}

              {showFollowUps && (
                <div className="flex flex-wrap gap-1.5 pl-11">
                  {FOLLOW_UPS.map(s => (
                    <button key={s} type="button" onClick={() => submit(s)}
                      className="rounded-full border border-[#E5E7EB] bg-white px-3 py-1.5 text-[13px] font-medium transition-colors hover:border-[#00B14F] hover:bg-[#F7FAF8]">
                      {s}
                    </button>
                  ))}
                </div>
              )}

              {pending && (
                <div className="ml-11 rounded-2xl border border-[#F59E0B] bg-[#FFFBEB] p-4"
                  role="alertdialog" aria-label="Tool call approval">
                  <p className="flex items-center gap-2 text-sm font-semibold text-[#92400E]">
                    <ShieldAlert size={17} /> Approval needed
                    {pending.approval_tier && (
                      <span className="rounded-full bg-[#FEF3C7] px-2 py-0.5 text-xs font-semibold">
                        {pending.approval_tier}
                      </span>
                    )}
                  </p>
                  <p className="mt-1.5 text-sm text-[#555]">
                    The assistant wants to run{" "}
                    <span className="font-semibold text-[#2E2E2E]">
                      {friendlyToolName(pending.tool)}
                    </span>
                    {pending.expires_at && <> · expires {fmtTime(pending.expires_at)}</>}.
                    Nothing has run yet.
                  </p>
                  {pendingPreview && pendingPreview.lines.map((line, i) => (
                    <p key={i} className="mt-1.5 text-sm text-[#555]">{line}</p>
                  ))}
                  {pendingPreview && pendingPreview.money.length > 0 && (
                    <dl className="mt-2 flex flex-wrap gap-1.5">
                      {pendingPreview.money.map(m => (
                        <span key={`${m.label}-${m.value}`}
                          className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 text-xs">
                          <dt className="text-[#777]">{m.label}</dt>
                          <dd className="font-semibold tabular-nums">{m.value}</dd>
                        </span>
                      ))}
                    </dl>
                  )}
                  {argsText(pending.preview ?? pending.args_summary) && (
                    <details className="group mt-2">
                      <summary className="flex cursor-pointer list-none items-center gap-1 text-[13px] font-medium text-[#92400E] [&::-webkit-details-marker]:hidden">
                        Details
                        <ChevronDown size={14}
                          className="transition-transform group-open:rotate-180" />
                      </summary>
                      <pre className="mt-1.5 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-xl bg-white px-3 py-2 font-mono text-xs text-[#555]">
                        {argsText(pending.preview ?? pending.args_summary)}
                      </pre>
                    </details>
                  )}
                  <div className="mt-3 flex flex-wrap gap-2">
                    <button type="button" disabled={confirm.isPending}
                      onClick={() => businessId && confirm.mutate({
                        approve: true, businessId,
                        pendingId: pending.id, conversationId })}
                      className="btn-primary inline-flex items-center gap-1.5 disabled:opacity-50">
                      {confirm.isPending
                        ? <Loader2 size={15} className="animate-spin" />
                        : <Check size={15} />} Approve and run
                    </button>
                    <button type="button" disabled={confirm.isPending}
                      onClick={() => businessId && confirm.mutate({
                        approve: false, businessId,
                        pendingId: pending.id, conversationId })}
                      className="btn-ghost inline-flex items-center gap-1.5 disabled:opacity-50">
                      <X size={15} /> Reject
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* error */}
        {error && (
          <div className="mx-4 mb-3 flex items-start gap-2.5 rounded-xl bg-[#FEE2E2] px-4 py-3 text-sm text-[#B91C1C]"
            role="alert">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" />
            <span className="min-w-0 flex-1">
              {error.text}
              {error.status === 503 && (
                <span className="block text-[13px]">
                  AI is not configured yet — an admin can set the OpenRouter key
                  and model in Settings → LLM, then try again.
                </span>
              )}
              {error.status === 403 && (
                <span className="block text-[13px]">
                  If the chatbot is switched off, an admin can enable it in
                  Settings → MCP (master switch + chatbot channel).
                </span>
              )}
              {error.status === 409 && (
                <span className="block text-[13px]">
                  Approve or reject the pending tool call above first.
                </span>
              )}
            </span>
            <button type="button" aria-label="Dismiss error"
              className="shrink-0 font-semibold" onClick={() => setError(null)}>
              <X size={15} />
            </button>
          </div>
        )}

        {/* composer (sticky: pinned under the scrolling thread) */}
        <div className="sticky bottom-0 border-t border-[#E5E7EB] bg-white px-4 py-3">
          <div className="mx-auto flex max-w-3xl items-end gap-2">
            <label className="min-w-0 flex-1">
              <span className="sr-only">Message the assistant</span>
              <textarea ref={composerRef} rows={2} value={draft}
                disabled={busy || !!pending}
                placeholder={pending
                  ? "Approve or reject the pending tool call to continue…"
                  : `Ask about ${businessName ?? "this business"}…`}
                className="input !h-auto resize-none py-2.5 disabled:opacity-60"
                onChange={e => setDraft(e.target.value)}
                onKeyDown={e => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    submit(draft);
                  }
                }} />
            </label>
            <button type="button" disabled={busy || !!pending || !draft.trim()}
              onClick={() => submit(draft)} aria-label="Send message"
              className="btn-primary inline-flex h-11 shrink-0 items-center gap-1.5 disabled:opacity-50">
              {send.isPending
                ? <Loader2 size={16} className="animate-spin" />
                : <Send size={16} />}
              <span className="hidden sm:inline">Send</span>
            </button>
          </div>
          <p className="mx-auto mt-1.5 max-w-3xl text-xs text-[#777]">
            Enter to send · Shift+Enter for a new line. Tool calls are logged
            in Settings → MCP usage.
          </p>
        </div>
      </div>
    </div>
  );
}
