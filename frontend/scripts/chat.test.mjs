/* Chat helpers (lib/chat.ts): markdown AST, SSE frames, tool labels,
   durations, timestamps, preview money summaries, copilot stages. */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  copilotStage, createSseParser, formatDuration, formatTimestamp,
  friendlyToolName, parseInline, parseMarkdown, summarizePreview,
} from "../src/lib/chat.ts";

test("friendly tool names strip crm_ and humanize", () => {
  assert.equal(friendlyToolName("crm_finance_summary"), "Finance summary");
  assert.equal(friendlyToolName("crm_list_contacts"), "List contacts");
  assert.equal(friendlyToolName("health"), "Health");
});

test("durations render ms / s / m", () => {
  assert.equal(formatDuration(240), "240 ms");
  assert.equal(formatDuration(1234), "1.2 s");
  assert.equal(formatDuration(65_000), "1m 5s");
  assert.equal(formatDuration(null), null);
  assert.equal(formatDuration(-1), null);
});

test("timestamps: time today, date otherwise", () => {
  const now = new Date(2027, 0, 2, 12, 0);
  assert.equal(formatTimestamp(new Date(2027, 0, 2, 9, 5).toISOString(), now), "09:05");
  assert.match(formatTimestamp(new Date(2026, 11, 30, 9, 5).toISOString(), now),
    /30 Dec 2026/);
  assert.equal(formatTimestamp("not-a-date", now), "");
  assert.equal(formatTimestamp(null, now), "");
});

test("copilot stage rotates by elapsed time", () => {
  assert.equal(copilotStage(0), "Thinking");
  assert.equal(copilotStage(3000), "Fetching CRM data");
  assert.equal(copilotStage(9000), "Writing answer");
});

test("preview summary keeps formatted money, never raw minor", () => {
  const out = summarizePreview({
    preview: {
      amount_minor: 1_000_000, amount_formatted: "10,000 HUF",
      nested: { mrr_minor: 250_000, mrr_formatted: "2,500 HUF" },
      summary: "Create invoice for Acme",
    },
  });
  assert.deepEqual(out.money, [
    { label: "Amount", value: "10,000 HUF" },
    { label: "Mrr", value: "2,500 HUF" },
  ]);
  assert.deepEqual(out.lines, ["Create invoice for Acme"]);
  assert.deepEqual(summarizePreview(null), { money: [], lines: [] });
});

test("SSE parser: split chunks, CRLF, comments, multi-line data", () => {
  const p = createSseParser();
  assert.deepEqual(p.feed(": heartbeat\n\ndata: {\"type\":\"sta"), []);
  const frames = p.feed("tus\"}\r\n\r\nevent: x\ndata: line1\ndata: line2\n\n");
  assert.deepEqual(frames, [
    { event: "message", data: "{\"type\":\"status\"}" },
    { event: "x", data: "line1\nline2" },
  ]);
  assert.deepEqual(p.feed("data: tail"), []);
  assert.deepEqual(p.flush(), [{ event: "message", data: "tail" }]);
});

test("markdown blocks: heading, list, table, code, quote, hr", () => {
  const blocks = parseMarkdown([
    "## Revenue",
    "",
    "Collected **10,000 HUF** this month.",
    "",
    "- Deals: 3",
    "- MRR: `2,500 HUF`",
    "",
    "| Stage | Deals |",
    "| --- | ---: |",
    "| Won | 2 |",
    "",
    "```json",
    "{\"ok\": true}",
    "```",
    "",
    "> note",
    "",
    "---",
  ].join("\n"));
  assert.deepEqual(blocks.map(b => b.kind),
    ["heading", "paragraph", "list", "table", "code", "quote", "hr"]);
  assert.equal(blocks[3].rows.length, 1);
  assert.equal(blocks[4].lang, "json");
  assert.equal(blocks[2].items.length, 2);
});

test("markdown ordered + nested list levels", () => {
  const [list] = parseMarkdown("1. first\n2. second\n  - nested is separate list");
  assert.equal(list.kind, "list");
  assert.equal(list.ordered, true);
  assert.equal(list.items.length, 2);
});

test("inline: bold/italic/code/strike/link, snake_case untouched", () => {
  const nodes = parseInline(
    "**bold** *it* `code` ~~old~~ [docs](https://example.com) crm_finance_summary");
  assert.deepEqual(nodes.map(n => n.kind),
    ["bold", "text", "italic", "text", "code", "text", "strike", "text",
     "link", "text"]);
  assert.match(nodes.at(-1).text, /crm_finance_summary/);
});

test("inline: unsafe link hrefs degrade to text, bare urls linkify", () => {
  const bad = parseInline("[click](javascript:alert(1))");
  assert.ok(bad.every(n => n.kind !== "link"));
  const bare = parseInline("see https://example.com/x.");
  const link = bare.find(n => n.kind === "link");
  assert.equal(link.href, "https://example.com/x");
});

test("markdown keeps raw HTML as inert text", () => {
  const [para] = parseMarkdown("<script>alert(1)</script> hello");
  assert.equal(para.kind, "paragraph");
  assert.match(para.children.map(n => n.text ?? "").join(""), /<script>/);
});
