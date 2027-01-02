/**
 * Pure helpers for the CRM chat surfaces (Assistant page + Copilot drawer):
 * friendly tool names, durations, preview summaries, SSE frame parsing and
 * a small safe markdown parser (AST only — rendering lives in
 * components/Markdown.tsx, no dangerouslySetInnerHTML anywhere).
 * No React imports so node --test can cover it (scripts/chat.test.mjs).
 */

// ------------------------------------------------------------------ labels

/** crm_finance_summary -> "Finance summary"; unknown names humanized too. */
export function friendlyToolName(tool: string): string {
  const words = tool.replace(/^crm_/, "").split(/[_\-\s]+/).filter(Boolean);
  if (words.length === 0) return tool || "Tool";
  const text = words.join(" ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function formatDuration(ms?: number | null): string | null {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return null;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
  const m = Math.floor(ms / 60_000);
  const s = Math.round((ms % 60_000) / 1000);
  return s ? `${m}m ${s}s` : `${m}m`;
}

/** Bubble timestamp: time today, "12 Jan · 14:05" otherwise. */
export function formatTimestamp(
  value?: string | null, now: Date = new Date(),
): string {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  const time = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const sameDay = d.getFullYear() === now.getFullYear()
    && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  if (sameDay) return time;
  const day = d.toLocaleDateString("en-GB", { day: "2-digit", month: "short" });
  return d.getFullYear() === now.getFullYear() ? `${day} · ${time}`
    : `${day} ${d.getFullYear()} · ${time}`;
}

/**
 * Copilot endpoint is non-streaming, so its activity line rotates by
 * elapsed time only (honest staging, not server events).
 */
export function copilotStage(elapsedMs: number): string {
  if (elapsedMs < 1500) return "Thinking";
  if (elapsedMs < 7000) return "Fetching CRM data";
  return "Writing answer";
}

// ------------------------------------------------------- preview summaries

export type PreviewSummary = {
  money: { label: string; value: string }[];
  lines: string[];
};

const asRecord = (v: unknown): Record<string, unknown> | null =>
  v && typeof v === "object" && !Array.isArray(v)
    ? (v as Record<string, unknown>) : null;

const humanizeKey = (key: string) => {
  const text = key.replace(/_formatted$/, "").replace(/_/g, " ").trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : key;
};

/**
 * Pull display-ready bits out of a tool preview / args summary: every
 * `*_formatted` money string (backend formats minor units, so the UI never
 * shows raw ×100 values) plus short summary/message lines. Capped + deduped.
 */
export function summarizePreview(value: unknown): PreviewSummary {
  const money: PreviewSummary["money"] = [];
  const lines: string[] = [];
  const seen = new Set<string>();
  const walk = (v: unknown, depth: number) => {
    if (depth > 4 || money.length >= 8) return;
    if (Array.isArray(v)) {
      for (const item of v.slice(0, 10)) walk(item, depth + 1);
      return;
    }
    const rec = asRecord(v);
    if (!rec) return;
    for (const [key, raw] of Object.entries(rec)) {
      if (key.endsWith("_formatted") && typeof raw === "string" && raw.trim()) {
        const label = humanizeKey(key);
        const sig = `${label}=${raw}`;
        if (!seen.has(sig) && money.length < 8) {
          seen.add(sig);
          money.push({ label, value: raw });
        }
      } else if (
        (key === "summary" || key === "message" || key === "preview_summary")
        && typeof raw === "string" && raw.trim() && raw.length <= 300
        && !seen.has(raw) && lines.length < 4
      ) {
        seen.add(raw);
        lines.push(raw.trim());
      } else if (raw && typeof raw === "object") {
        walk(raw, depth + 1);
      }
    }
  };
  walk(value, 0);
  return { money, lines };
}

// --------------------------------------------------------------------- SSE

export type SseEvent = { event: string; data: string };

/**
 * Incremental SSE frame parser: feed decoded chunks, get complete frames.
 * Handles \n and \r\n, multi-line data:, comments/heartbeats, and a frame
 * split across chunks. Call flush() at stream end for a trailing frame.
 */
export function createSseParser() {
  let buffer = "";
  const parseFrame = (frame: string): SseEvent | null => {
    let event = "message";
    const data: string[] = [];
    for (const line of frame.split(/\r?\n/)) {
      if (!line || line.startsWith(":")) continue;
      const idx = line.indexOf(":");
      const field = idx === -1 ? line : line.slice(0, idx);
      const val = idx === -1 ? "" : line.slice(idx + 1).replace(/^ /, "");
      if (field === "event") event = val;
      else if (field === "data") data.push(val);
    }
    return data.length ? { event, data: data.join("\n") } : null;
  };
  return {
    feed(chunk: string): SseEvent[] {
      buffer += chunk;
      const out: SseEvent[] = [];
      for (;;) {
        const m = /\r?\n\r?\n/.exec(buffer);
        if (!m) break;
        const frame = buffer.slice(0, m.index);
        buffer = buffer.slice(m.index + m[0].length);
        const parsed = parseFrame(frame);
        if (parsed) out.push(parsed);
      }
      return out;
    },
    flush(): SseEvent[] {
      const rest = buffer;
      buffer = "";
      const parsed = rest.trim() ? parseFrame(rest) : null;
      return parsed ? [parsed] : [];
    },
  };
}

// ---------------------------------------------------------------- markdown

export type InlineNode =
  | { kind: "text"; text: string }
  | { kind: "bold" | "italic" | "strike"; children: InlineNode[] }
  | { kind: "code"; text: string }
  | { kind: "link"; href: string; children: InlineNode[] };

export type BlockNode =
  | { kind: "heading"; level: number; children: InlineNode[] }
  | { kind: "paragraph"; children: InlineNode[] }
  | { kind: "list"; ordered: boolean; items: { level: number; children: InlineNode[] }[] }
  | { kind: "code"; lang: string; text: string }
  | { kind: "table"; header: InlineNode[][]; rows: InlineNode[][][] }
  | { kind: "quote"; children: InlineNode[] }
  | { kind: "hr" };

const SAFE_HREF = /^(https?:\/\/|mailto:|\/(?![/]))/i;
export const isSafeHref = (href: string) => SAFE_HREF.test(href.trim());

const INLINE_PATTERN = [
  "`([^`]+)`", // 1 code
  "\\*\\*([^*]+)\\*\\*", // 2 bold **
  "__([^_]+)__", // 3 bold __
  "~~([^~]+)~~", // 4 strike
  "\\[([^\\]]+)\\]\\(([^)\\s]+)\\)", // 5,6 link
  "\\*([^\\s*][^*]*?)\\*", // 7 italic *
  "(?<![\\w])_([^\\s_][^_]*?)_(?![\\w])", // 8 italic _ (not snake_case)
  "(https?:\\/\\/[^\\s<>\"')\\]]+)", // 9 bare url
].join("|");

export function parseInline(text: string): InlineNode[] {
  // Fresh regex per call: parseInline recurses for bold/italic/link text,
  // and a shared global regex would have its lastIndex clobbered.
  const re = new RegExp(INLINE_PATTERN, "g");
  const out: InlineNode[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push({ kind: "text", text: text.slice(last, m.index) });
    const [, code, boldStar, boldUnder, strike, linkText, linkHref,
      italicStar, italicUnder, bareUrl] = m;
    if (code !== undefined) out.push({ kind: "code", text: code });
    else if (boldStar !== undefined || boldUnder !== undefined) {
      out.push({ kind: "bold", children: parseInline(boldStar ?? boldUnder) });
    } else if (strike !== undefined) {
      out.push({ kind: "strike", children: parseInline(strike) });
    } else if (linkText !== undefined) {
      const href = linkHref.trim();
      if (isSafeHref(href)) out.push({ kind: "link", href, children: parseInline(linkText) });
      else out.push({ kind: "text", text: linkText });
    } else if (italicStar !== undefined || italicUnder !== undefined) {
      out.push({ kind: "italic", children: parseInline(italicStar ?? italicUnder) });
    } else if (bareUrl !== undefined) {
      const href = bareUrl.replace(/[.,;:!?]+$/, "");
      out.push({ kind: "link", href, children: [{ kind: "text", text: href }] });
      const trailing = bareUrl.slice(href.length);
      if (trailing) out.push({ kind: "text", text: trailing });
    }
    last = m.index + m[0].length;
    if (m[0].length === 0) re.lastIndex += 1;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out;
}

const splitRow = (line: string): string[] =>
  line.trim().replace(/^\|/, "").replace(/\|$/, "")
    .split("|").map(c => c.trim());
const isTableSep = (line: string) =>
  /^\|?[\s:|-]+\|?$/.test(line.trim()) && line.includes("-")
  && splitRow(line).every(c => /^:?-{1,}:?$/.test(c));

/** Small markdown subset for chat answers: headings, lists, tables, code
 *  fences, quotes, rules, paragraphs + inline bold/italic/code/links. */
export function parseMarkdown(source: string): BlockNode[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: BlockNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }

    const fence = /^```(\S*)\s*$/.exec(line.trim());
    if (fence) {
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !/^```\s*$/.test(lines[i].trim())) {
        body.push(lines[i]); i += 1;
      }
      i += 1; // closing fence (or EOF)
      blocks.push({ kind: "code", lang: fence[1], text: body.join("\n") });
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line.trim());
    if (heading) {
      blocks.push({
        kind: "heading", level: heading[1].length,
        children: parseInline(heading[2].trim()),
      });
      i += 1; continue;
    }

    if (/^(-{3,}|\*{3,}|_{3,})$/.test(line.trim())) {
      blocks.push({ kind: "hr" }); i += 1; continue;
    }

    if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const header = splitRow(line).map(parseInline);
      const rows: InlineNode[][][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        const cells = splitRow(lines[i]);
        while (cells.length < header.length) cells.push("");
        rows.push(cells.slice(0, header.length).map(parseInline));
        i += 1;
      }
      blocks.push({ kind: "table", header, rows });
      continue;
    }

    const listItem = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(line);
    if (listItem) {
      const ordered = /\d/.test(listItem[2]);
      const items: { level: number; children: InlineNode[] }[] = [];
      while (i < lines.length) {
        const m = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(lines[i]);
        if (!m || /\d/.test(m[2]) !== ordered) break;
        items.push({
          level: Math.min(2, Math.floor(m[1].replace(/\t/g, "  ").length / 2)),
          children: parseInline(m[3].trim()),
        });
        i += 1;
      }
      blocks.push({ kind: "list", ordered, items });
      continue;
    }

    if (/^>\s?/.test(line.trim())) {
      const quoted: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
        quoted.push(lines[i].trim().replace(/^>\s?/, "")); i += 1;
      }
      blocks.push({ kind: "quote", children: parseInline(quoted.join("\n")) });
      continue;
    }

    const para: string[] = [line.trim()];
    i += 1;
    while (i < lines.length && lines[i].trim()
      && !/^(#{1,6})\s/.test(lines[i].trim())
      && !/^```/.test(lines[i].trim())
      && !/^(\s*)([-*+]|\d+[.)])\s+/.test(lines[i])
      && !/^>\s?/.test(lines[i].trim())
      && !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))) {
      para.push(lines[i].trim()); i += 1;
    }
    blocks.push({ kind: "paragraph", children: parseInline(para.join("\n")) });
  }
  return blocks;
}
