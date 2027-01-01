import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, Bot, Building2, Check, CheckCircle2, ExternalLink,
  History, Loader2, MessageSquarePlus, Send, ShieldAlert, Sparkles,
  User, Wrench, X, XCircle,
} from "lucide-react";
import { api, type ApiError } from "../lib/api";

/**
 * In-CRM chatbot panel. Parent mounts it as a page or drawer; it owns its
 * header, conversation history, message thread and composer. It acts only
 * in the given business, as the signed-in user, over the same tool
 * registry as external MCP. Confirm/admin-only tool calls pause as a
 * pending confirmation the user approves or rejects here.
 */

type ToolCallResult = { tool: string; success: boolean; error_code?: string | null };
type PendingConfirmation = {
  id: string; tool: string; args_summary?: unknown;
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

const SUGGESTIONS = [
  "Summarize my pipeline: how many open deals per stage and their total value?",
  "Which deals need a next action this week?",
  "Show recent contacts and anything that needs attention.",
  "What revenue did we collect this month?",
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
    const s = JSON.stringify(v);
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

/** Render plain text with http(s) and root-relative URLs as links. */
function Linkified({ text }: { text: string }) {
  const parts = useMemo(
    () => text.split(/(\bhttps?:\/\/[^\s<>"')]+|\/[a-z][a-z0-9\-_/]*(?:\?[^\s<>"')]+)?)/gi),
    [text]);
  return (
    <>
      {parts.map((part, i) =>
        /^(https?:\/\/|\/)/.test(part) ? (
          <a key={i} href={part}
            {...(part.startsWith("http") ? { target: "_blank", rel: "noreferrer" } : {})}
            className="break-all font-medium text-[#007A38] underline underline-offset-2">
            {part}
          </a>
        ) : (
          <span key={i}>{part}</span>
        ))}
    </>
  );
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

function ToolCards({ message }: { message: ChatMessage }) {
  const calls = Array.isArray(message.tool_calls) ? message.tool_calls : [];
  const results = message.results ?? [];
  if (calls.length === 0 && results.length === 0) return null;
  const rows = results.length > 0
    ? results.map(r => ({
        name: r.tool, success: r.success as boolean | null,
        error: r.error_code ?? null, args: null as string | null,
      }))
    : calls.map(c => {
        const rec = asRecord(c);
        const fn = asRecord(rec?.function);
        const name =
          (typeof rec?.name === "string" && rec.name) ||
          (typeof fn?.name === "string" && fn.name) ||
          (typeof rec?.tool === "string" && rec.tool) || "tool";
        return {
          name, success: null as boolean | null, error: null as string | null,
          args: argsText(rec?.arguments ?? fn?.arguments ?? rec?.args_summary),
        };
      });
  return (
    <span className="mt-2 block space-y-1.5">
      {rows.map((r, i) => (
        <span key={i} className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-[13px] ${
          r.success === false
            ? "border-[#FECACA] bg-[#FEF2F2]"
            : "border-[#E5E7EB] bg-[#F7F7F7]"}`}>
          <Wrench size={14} className="mt-0.5 shrink-0 text-[#777]" />
          <span className="min-w-0 flex-1">
            <span className="font-mono text-xs font-semibold">{r.name}</span>
            {r.args && (
              <span className="block truncate font-mono text-xs text-[#777]" title={r.args}>
                {r.args}
              </span>
            )}
            {r.error && <span className="block text-xs text-[#B91C1C]">{r.error}</span>}
          </span>
          {r.success === true && <CheckCircle2 size={15} className="shrink-0 text-[#00B14F]" />}
          {r.success === false && <XCircle size={15} className="shrink-0 text-[#DC2626]" />}
        </span>
      ))}
    </span>
  );
}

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
  const threadRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  // Reset everything when the business context changes.
  useEffect(() => {
    setConversationId(null); setMessages([]); setPending(null);
    setDraft(""); setError(null);
  }, [businessId]);

  useEffect(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, pending]);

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

  const applyResponse = (res: ChatResponse) => {
    setConversationId(res.conversation_id);
    setPending(res.pending_confirmation ?? null);
    setMessages(prev => {
      const msg: ChatMessage = {
        ...res.message,
        results: res.tool_calls ?? [],
        usage: res.usage,
      };
      // The server message may already be the last local one (confirm flow).
      return prev.some(m => m.id === msg.id)
        ? prev.map(m => (m.id === msg.id ? msg : m))
        : [...prev, msg];
    });
    void qc.invalidateQueries({ queryKey: ["chat-conversations", businessId] });
  };

  const send = useMutation({
    mutationFn: (text: string) => api.post<ChatResponse>(
      `/api/v1/businesses/${businessId}/chat`,
      { message: text, ...(conversationId ? { conversation_id: conversationId } : {}) }),
    onSuccess: res => { setError(null); applyResponse(res); },
    onError: (e, text) => {
      // Restore the draft and drop the optimistic bubble so nothing looks sent.
      setDraft(text);
      setMessages(prev => prev.filter(m => !m.id.startsWith("local-")));
      setError({ text: errText(e), status: errStatus(e) });
    },
  });

  const confirm = useMutation({
    mutationFn: (approve: boolean) => api.post<ChatResponse>(
      `/api/v1/businesses/${businessId}/chat/confirm`,
      { id: pending?.id, approve,
        ...(conversationId ? { conversation_id: conversationId } : {}) }),
    onSuccess: res => { setError(null); applyResponse(res); },
    onError: e => setError({ text: errText(e), status: errStatus(e) }),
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
    send.mutate(text);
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
          <p className="flex items-center gap-2 px-2 py-3 text-sm text-[#777]">
            <Loader2 size={15} className="animate-spin" /> Loading history…
          </p>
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
            <p className="flex items-center gap-2 text-sm text-[#777]">
              <Loader2 size={15} className="animate-spin" /> Loading conversation…
            </p>
          ) : messages.length === 0 ? (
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
                return (
                  <div key={m.id} className={`flex gap-2.5 ${isUser ? "flex-row-reverse" : ""}`}>
                    <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full ${
                      isUser ? "bg-[#00B14F] text-white" : "bg-[#2E2E2E] text-white"}`}>
                      {isUser ? <User size={15} /> : <Bot size={15} />}
                    </span>
                    <div className={`min-w-0 max-w-[85%] rounded-2xl px-4 py-3 ${
                      isUser ? "bg-[#E3FAF5]" : "bg-[#F7F7F7]"}`}>
                      {m.content.trim() ? (
                        <p className="whitespace-pre-wrap break-words text-sm leading-6">
                          <Linkified text={m.content} />
                        </p>
                      ) : (
                        !isUser && <p className="text-sm italic text-[#777]">Working with tools…</p>
                      )}
                      {!isUser && <ToolCards message={m} />}
                      {!isUser && <LinkChips links={extractLinks(m.tool_calls)} />}
                      {!isUser && (model || tokens != null || cost) && (
                        <p className="mt-2 border-t border-[#E5E7EB] pt-1.5 text-xs text-[#777]">
                          {[model, tokens != null ? `${tokens.toLocaleString("en-US")} tokens` : null, cost]
                            .filter(Boolean).join(" · ")}
                        </p>
                      )}
                    </div>
                  </div>
                );
              })}

              {send.isPending && (
                <div className="flex items-center gap-2.5 text-sm text-[#777]">
                  <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#2E2E2E] text-white">
                    <Bot size={15} />
                  </span>
                  <Loader2 size={15} className="animate-spin" /> Thinking and checking your CRM…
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
                    <span className="font-mono text-[13px] font-semibold text-[#2E2E2E]">
                      {pending.tool}
                    </span>
                    {pending.expires_at && <> · expires {fmtTime(pending.expires_at)}</>}.
                    Nothing has run yet.
                  </p>
                  {argsText(pending.args_summary) && (
                    <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-xl bg-white px-3 py-2 font-mono text-xs text-[#555]">
                      {argsText(pending.args_summary)}
                    </pre>
                  )}
                  <div className="mt-3 flex flex-wrap gap-2">
                    <button type="button" disabled={confirm.isPending}
                      onClick={() => confirm.mutate(true)}
                      className="btn-primary inline-flex items-center gap-1.5 disabled:opacity-50">
                      {confirm.isPending
                        ? <Loader2 size={15} className="animate-spin" />
                        : <Check size={15} />} Approve and run
                    </button>
                    <button type="button" disabled={confirm.isPending}
                      onClick={() => confirm.mutate(false)}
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

        {/* composer */}
        <div className="border-t border-[#E5E7EB] px-4 py-3">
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
