import type { ReactNode } from "react";
import { Bot, Check, Loader2, User, X } from "lucide-react";
import {
  formatDuration, formatTimestamp, friendlyToolName, parseMarkdown,
  type BlockNode, type InlineNode,
} from "../lib/chat";

/** Shared chat look for the Assistant page and the Copilot drawer:
 *  green user bubbles right, grey assistant bubbles left with a Bot
 *  avatar, timestamps under bubbles, safe markdown (AST -> React nodes,
 *  never dangerouslySetInnerHTML) and a live activity line. */

function Inline({ nodes }: { nodes: InlineNode[] }) {
  return (
    <>
      {nodes.map((n, i) => {
        switch (n.kind) {
          case "text": return <span key={i}>{n.text}</span>;
          case "bold": return <strong key={i} className="font-semibold"><Inline nodes={n.children} /></strong>;
          case "italic": return <em key={i}><Inline nodes={n.children} /></em>;
          case "strike": return <s key={i}><Inline nodes={n.children} /></s>;
          case "code":
            return (
              <code key={i} className="rounded bg-[#F0F2F1] px-1 py-0.5 font-mono text-[12.5px]">
                {n.text}
              </code>
            );
          case "link":
            return (
              <a key={i} href={n.href}
                {...(n.href.startsWith("http") ? { target: "_blank", rel: "noreferrer" } : {})}
                className="break-all font-medium text-[#007A38] underline underline-offset-2">
                <Inline nodes={n.children} />
              </a>
            );
        }
      })}
    </>
  );
}

function Block({ block }: { block: BlockNode }) {
  switch (block.kind) {
    case "heading": {
      const cls = block.level <= 2
        ? "text-[15px] font-semibold" : "text-sm font-semibold";
      return <p className={`${cls} mt-2 first:mt-0`}><Inline nodes={block.children} /></p>;
    }
    case "paragraph":
      return (
        <p className="mt-2 whitespace-pre-wrap break-words first:mt-0">
          <Inline nodes={block.children} />
        </p>
      );
    case "list": {
      const Tag = block.ordered ? "ol" : "ul";
      return (
        <Tag className={`mt-2 space-y-1 first:mt-0 ${block.ordered ? "list-decimal" : "list-disc"}`}>
          {block.items.map((item, i) => (
            <li key={i} className="break-words"
              style={{ marginLeft: `${20 + item.level * 16}px` }}>
              <Inline nodes={item.children} />
            </li>
          ))}
        </Tag>
      );
    }
    case "code":
      return (
        <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-all rounded-xl bg-[#2E2E2E] px-3 py-2.5 font-mono text-xs leading-5 text-[#F7F7F7] first:mt-0">
          {block.text}
        </pre>
      );
    case "table":
      return (
        <div className="mt-2 overflow-x-auto first:mt-0">
          <table className="w-full border-collapse text-[13px]">
            <thead>
              <tr>
                {block.header.map((cell, i) => (
                  <th key={i} className="border-b border-[#C9C9C9] px-2 py-1.5 text-left font-semibold">
                    <Inline nodes={cell} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, r) => (
                <tr key={r} className="border-b border-[#E5E7EB] last:border-0">
                  {row.map((cell, c) => (
                    <td key={c} className="px-2 py-1.5 align-top tabular-nums">
                      <Inline nodes={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "quote":
      return (
        <blockquote className="mt-2 whitespace-pre-wrap break-words border-l-[3px] border-[#00B14F] pl-3 text-[#555] first:mt-0">
          <Inline nodes={block.children} />
        </blockquote>
      );
    case "hr":
      return <hr className="my-3 border-[#E5E7EB]" />;
  }
}

export function Markdown({ text }: { text: string }) {
  return (
    <div className="text-sm leading-6">
      {parseMarkdown(text).map((b, i) => <Block key={i} block={b} />)}
    </div>
  );
}

export function ChatBubble({ role, at, children, footer }: {
  role: "user" | "assistant";
  at?: string | null;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const isUser = role === "user";
  const time = formatTimestamp(at);
  return (
    <div className={`flex gap-2.5 ${isUser ? "flex-row-reverse" : ""}`}>
      <span aria-hidden
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full ${
          isUser ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#2E2E2E] text-white"}`}>
        {isUser ? <User size={15} /> : <Bot size={15} />}
      </span>
      <div className={`flex min-w-0 max-w-[85%] flex-col ${isUser ? "items-end" : "items-start"}`}>
        <div className={`min-w-0 rounded-2xl px-4 py-3 ${
          isUser
            ? "rounded-br-md bg-[#00B14F] text-white"
            : "rounded-bl-md border border-[#E5E7EB] bg-[#F7F7F7]"}`}>
          {children}
        </div>
        {(time || footer) && (
          <p className="mt-1 px-1 text-xs text-[#777]">
            {[time, footer].filter(Boolean).map((part, i) => (
              <span key={i}>{i > 0 ? " · " : ""}{part}</span>
            ))}
          </p>
        )}
      </div>
    </div>
  );
}

export type ActivityStep = {
  tool: string;
  state: "running" | "done" | "failed";
  durationMs?: number | null;
  summary?: string | null;
  errorCode?: string | null;
};

export function AnimatedDots() {
  return (
    <span aria-hidden className="inline-flex items-end gap-0.5 pb-1">
      {[0, 1, 2].map(i => (
        <span key={i}
          className="h-1.5 w-1.5 rounded-full bg-[#00B14F] motion-safe:animate-bounce"
          style={{ animationDelay: `${i * 160}ms` }} />
      ))}
    </span>
  );
}

/** Live activity: spinner + current stage label + completed tool steps. */
export function ActivityLine({ label, steps = [] }: {
  label: string; steps?: ActivityStep[];
}) {
  return (
    <div className="flex gap-2.5" role="status" aria-label={label}>
      <span aria-hidden className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#2E2E2E] text-white">
        <Bot size={15} />
      </span>
      <div className="min-w-0 max-w-[85%] rounded-2xl rounded-bl-md border border-[#E5E7EB] bg-[#F7F7F7] px-4 py-3">
        <p className="flex items-center gap-2 text-sm text-[#555]">
          <Loader2 size={15} className="shrink-0 text-[#00B14F] motion-safe:animate-spin" />
          <span className="min-w-0">{label}</span>
          <AnimatedDots />
        </p>
        {steps.length > 0 && (
          <ul className="mt-2 space-y-1 border-t border-[#E5E7EB] pt-2">
            {steps.map((s, i) => (
              <li key={i} className="flex items-start gap-2 text-[13px]">
                {s.state === "running"
                  ? <Loader2 size={14} className="mt-0.5 shrink-0 text-[#00B14F] motion-safe:animate-spin" />
                  : s.state === "failed"
                    ? <X size={14} className="mt-0.5 shrink-0 text-[#DC2626]" />
                    : <Check size={14} className="mt-0.5 shrink-0 text-[#00B14F]" />}
                <span className="min-w-0 flex-1">
                  <span className="font-medium">{friendlyToolName(s.tool)}</span>
                  {s.summary && <span className="text-[#555]"> — {s.summary}</span>}
                  {s.state === "failed" && s.errorCode && (
                    <span className="text-[#B91C1C]"> ({s.errorCode})</span>
                  )}
                </span>
                {formatDuration(s.durationMs) && (
                  <span className="shrink-0 tabular-nums text-xs text-[#777]">
                    {formatDuration(s.durationMs)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
