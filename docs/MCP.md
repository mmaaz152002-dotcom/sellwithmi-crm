# MCP.md — Model Context Protocol Design (Living Document)

> **Status: P0–P7 COMPLETE — BACKEND BUILT (2027-01-02)** — registry,
> `POST /mcp`, admin toggles/tiers/usage API, audit/rate limits, proof
> tools `crm_health` + `crm_list_businesses`, **the in-CRM chatbot
> backend** (same registry; §7.8), the **43 P1 read-only
> reporting/search tools**, and the **20 P2 contacts/companies/deals/
> pipelines/products write tools** (§3.2–§3.3 incl. bulk actions,
> segments, deal delete and product upsert pulled forward from P5;
> registry total 65) plus the `crm_exit_reasons` write side
> (dual-mode tool), and the **16 P3 email/inbox/campaigns/sequences
> tools** (§3.4–§3.5) and the **10 P4 automations write tools**
> (§3.6 incl. `crm_update_automation` + `crm_delete_automation` added
> to the original 8) and the **14 P5 finance/projects write tools**
> (§3.7–§3.8 incl. `crm_manage_invoice` + `crm_import_ledger` added
> to the catalog in P5, plus the `crm_finance_categories` write side;
> registry total 105) and the **13 P6 admin/system tools**
> (§3.9–§3.10: the 12 remaining catalog tools plus the
> `crm_mcp_settings` meta tool added in P6; registry total 118,
> catalog 118) plus the **Won-deal Paid tool**
> `crm_set_deal_payment_status` (2027-01-02, §3.3; registry total
> 119, catalog 119) plus the **5 Smart Links tools** (2027-01-02,
> §3.4; registry total 124, catalog 124). P1 handlers live in
> `backend/app/mcp_tools_read.py`, P2 in `backend/app/mcp_tools_write.py`,
> P3 in `backend/app/mcp_tools_email.py`, P4 in
> `backend/app/mcp_tools_automations.py`, P5 in
> `backend/app/mcp_tools_finance_projects.py`, P6 in
> `backend/app/mcp_tools_admin.py`, all thin adapters over the
> existing router/service functions; master switch still defaults
> **OFF**, so nothing is exposed until an admin enables it. Confirm/
> bulk/destructive tools return an exact preview (handler-computed in
> a rolled-back savepoint) before executing; `dry_run` validates with
> zero side effects; write idempotency keys replay stored responses
> (migration 0023). Settings → MCP / chatbot UI is integrated
> separately. **P7 shipped resources + prompts (§4–§5), client setup
> docs ([`docs/MCP-CLIENTS.md`](MCP-CLIENTS.md)), the stdio proxy and
> hardening/load fixes (§8); the full catalog — 124 tools + 8
> resources + 5 prompts — is live.** Future tools follow the registry
> + this file's living-document rule.
>
> **Living-document rule (mandatory):** update this file **in the same commit**
> whenever app features or MCP tools change — new module, renamed permission,
> new/removed tool, changed approval tier, changed scope. If this file and the
> code disagree, fix this file immediately (same rule as `AGENTS.md`).
> A feature shipped without its MCP row updated is an incomplete commit.
>
> **Build order:** sequential, self-contained coding-agent prompts **P0–P7**
> in [`docs/MCP-PROMPTS.md`](MCP-PROMPTS.md). Run them strictly in order, one
> per session/commit; do not start a prompt until the previous one's done
> criteria pass. This file stays the design contract — if a prompt and this
> file disagree, this file wins and the prompt is fixed in the same commit.

## 1. Purpose

Expose the multi-business agency CRM (Khutbif AI, Sellwithmi, Agency Services;
more businesses addable without code changes) to AI assistants (Claude, Codex,
and any MCP client) so the owner can ask, in plain language:

- "How is Khutbif doing this month vs Sellwithmi?"
- "Build me a funnel: new mosque lead → intro email → wait 3 days → if no
  reply, task for me → if interested, move to Demo Booked."
- "Draft a paced campaign to mosques in Hungary, 500/day, weekdays only —
  show me the audience count before anything sends."
- "Which deals are stuck, who owes us money, what tasks are overdue?"

MCP is a **thin, permission-checked adapter over the existing backend
services** (`backend/app/routers/*`, `automation_service.py`,
`email_service.py`, `finance_ledger.py`, …). It must never bypass business
scoping, permissions, suppression, audit, or approval rules that the REST API
enforces. AI summarizes numbers from the database; it never invents counts
(AGENTS.md core rule, applies doubly here).

Non-goals: replacing the UI, raw SQL access, direct SMTP/IMAP access, exposing
secrets, autonomous sending without the approval tiers in §2.6.

### 1.1 Status legend

| Status | Meaning |
|---|---|
| `planned` | Idea only; no design detail yet. |
| `designed` | Specified in this file; not implemented. |
| `built` | Implemented, tested (incl. business-isolation + permission tests), documented here with the shipped tool name/scope/tier. |

### 1.2 Feature status

CRM feature status is grounded in `AGENTS.md` Current status (2027-01-01).
MCP prompts **P0–P7** in [`docs/MCP-PROMPTS.md`](MCP-PROMPTS.md) have all
shipped (§8); every row below is `built`. New features update their row in
the same commit.

| CRM module (source) | CRM status | MCP status | Prompt (`MCP-PROMPTS.md`) |
|---|---|---|---|
| MCP foundation: endpoint, auth, registry, Settings → MCP admin API + usage (§7), chatbot backend (§7.8) | — | built (backend; UI separate) | P0 + P0.5 |
| Multi-business + global dashboard, funnel/insights (`analytics.py`, Dashboard) | built | built (read) | P1 |
| Contacts/companies/tags/lists/segments/custom fields (`contacts.py`) | built | built (read + write) | P1 (read), P2 (write) |
| Pipelines/deals, stage history, exit reasons (`deals.py`) | built | built (read + write) | P1 (read), P2 (write) |
| Products/plans/prices (`deals.py`) | built | built (read + write) | P1 (read), P2 (write, pulled forward from P5) |
| Email campaigns, paced sending, audience builder (`email.py`) | built | built (read + write/send) | P1 (read), P3 (write/send) |
| Sequences, templates, block editor, brand kit (`email.py`, `email_design.py`) | built | built (read + write) | P1 (read), P3 (write) |
| Inbox, classification, AI summary, add-to-pipeline (`inbox.py`) | built | built (read + write/send) | P1 (read), P3 (write/send) |
| Visual automations: canvas, conditions, wait-for-event, goal (`automations.py`) | built | built (read/validate/simulate + write/publish/enroll) | P1 (read/validate/simulate), P4 (write/publish) |
| Finance ledger/subscriptions/invoices/payments/expenses, import (`finance.py`, `finance_ledger.py`) | built | built (read + write) | P1 (read), P5 (write) |
| Projects/tasks/calendar/booking (`projects.py`, `productivity.py`) | built | built (read + write) | P1 (read), P5 (write) |
| Email connections: system/campaign/inbox identities (`email_connections.py`) | built | built (status/health/DNS/test, never secrets) | P6 |
| LLM settings per task, AI usage/budget (`ai.py`) | built | built (get/update, key never shown) | P6 |
| API keys/webhooks, public API (`public_api.py`) | built | built (metadata + create/rotate/revoke, secret once) | P6 |
| Roles/permissions (`permissions.py`, `docs/PERMISSIONS.md`) | built | built (users/roles/businesses/MCP meta) | P6 |
| Admin logs + audit log (`admin_logs.py`, `audit.py`) | built | built (search/clear/jobs) | P0 (audit/usage), P6 (tools) |
| MCP resources + prompts (§4–§5), client setup, hardening | — | built (backend + docs) | P7 |

## 2. Architecture

### 2.1 Transports

| Transport | Endpoint / command | Audience | Notes |
|---|---|---|---|
| **Streamable HTTP** (primary) | `POST /mcp` on the backend (same FastAPI app, behind the existing nginx/Caddy proxy) | Hosted clients (Claude.ai connectors, remote agents) | Stateless JSON-RPC per MCP spec; SSE only if server-initiated notifications are added later. TLS required in prod; never expose on plain HTTP except localhost dev. |
| **stdio** (local) | `python -m app.mcp_stdio` (built P7, `backend/app/mcp_stdio.py`) | Local clients (Claude Desktop, Codex, Cursor) on the owner's PC | Thin proxy: reads `CRM_MCP_URL` + a per-business API key from env, forwards to the HTTP endpoint. No direct DB access from stdio — one code path, one auth/audit path. |

Both transports call the same tool implementations in-process (HTTP) — tool
logic lives in `backend/app/mcp_registry.py` + `mcp_tools_*.py` +
`mcp_resources.py`, each tool delegating to existing service functions, not
re-implementing business rules. The stdio proxy is one key = one business
per instance (run one per business); it holds no DB access.

### 2.2 Authentication

Two credential types, both resolving to *(user or key-owner, business set,
scopes)* before any tool runs:

1. **OAuth 2.1 (user-delegated, preferred for hosted clients)** — authorization
   code + PKCE against the CRM's own auth; access token short-lived
   (≤1 h), refresh rotating, revocable per client in Settings. The token acts
   **as that user**: their per-business roles/permissions apply exactly as in
   the UI. Consent screen lists requested scopes + businesses; user can grant
   a subset (e.g. Khutbif AI only, read-only).
2. **Per-business API keys (machine/local clients)** — reuse the existing
   Phase-12 key system (shown once, SHA-256 hash + prefix stored, expiry, IP
   allowlist CIDR, per-key rate limit, revoke/rotate immediate). A key is
   bound to **one business**, so cross-business access is impossible by
   construction. MCP scopes are granted per key at creation, capped by the
   key-owner's permissions in that business.

Unauthenticated requests get `401` with no tool list. Tool listing itself is
scope-filtered **and admin-toggle-filtered** (§7): a client only sees tools
its credential could call *and* that an admin has left enabled. A disabled
tool is absent from `tools/list` and a direct call is rejected (§7.3).

### 2.3 Scopes (mirror CRM permissions)

Scope names mirror `backend/app/permissions.py` one-to-one, prefixed `crm:`.
A tool requires its scope **and** the underlying permission in the target
business (defense in depth — scope alone never grants).

| Scope | Mirrors permission | Grants |
|---|---|---|
| `crm:business.view` | `business.view` | Business list, dashboard shell |
| `crm:contacts.view` / `crm:contacts.edit` / `crm:contacts.delete` | same | Contacts, companies, tags, lists, segments |
| `crm:deals.view` / `crm:deals.edit` / `crm:deals.delete` | same | Deals, stage moves, exit reasons |
| `crm:pipelines.manage` | `pipelines.manage` | Pipeline/stage structure |
| `crm:products.view` / `crm:products.manage` | same | Products/plans/prices |
| `crm:email.view` / `crm:email.edit` / `crm:email.send` | same | Campaigns, sequences, templates |
| `crm:email.accounts.manage` | `email.accounts.manage` | Email-connection **status** (never secrets) |
| `crm:inbox.view` / `crm:inbox.edit` / `crm:inbox.send` | same | Conversations, triage, replies |
| `crm:automations.view` / `crm:automations.edit` | same | Automations, runs, enrollments |
| `crm:projects.view` / `crm:projects.edit` | same | Projects, tasks, calendar |
| `crm:booking.manage` | `booking.manage` | Booking pages/bookings |
| `crm:finance.view` / `crm:finance.edit` | same | Ledger, subscriptions, invoices, payments |
| `crm:ai.view` / `crm:ai.use` / `crm:ai.manage` | same | AI settings/usage, AI-assisted tools |
| `crm:users.view` / `crm:users.manage` | same | Team members, roles |
| `crm:settings.edit` | `settings.edit` | Business settings |
| `crm:api_keys.manage` | `api_keys.manage` | API key/webhook metadata |
| `crm:audit.view` | `audit.view` | Audit + admin logs |

Convenience bundles at consent/key-creation only (expanded to the above,
never stored as magic scopes): `read-only` (all `*.view`), `sales`
(contacts/deals/inbox/email/automations view+edit, no finance),
`full` (everything the user holds).

### 2.4 Business isolation

- Every tool takes `business_id` (or `"all"` **only** where the table says
  so). `"all"` aggregates exclusively businesses where the credential holds
  the tool's permission — same rule as all-businesses analytics/inbox today.
- API-key credentials ignore/reject a mismatched `business_id` (`403
  business_mismatch`); they can never enumerate other businesses.
- Cross-business references (tag id from business A used in B) fail validation
  exactly as in the REST API; publish-time reference checks for automations
  are reused, not duplicated.
- Isolation is covered by tests per prompt (§8 acceptance criteria), mirroring
  BACKEND.md §2.

### 2.5 Audit log, rate limits, idempotency

- **Audit every call**: tool name, credential type + id (never the secret),
  user, business, scope used, approval tier + who confirmed, arguments
  **redacted** (emails hashed/last-4, bodies truncated, secrets stripped by
  the existing `system_log_service` redaction), result status, row counts,
  latency, request id. Written to `AuditLog` (who-did-what); failures also to
  admin system logs (diagnostics) per existing split.
- **Rate limits** (per credential, sliding window; defaults, admin-tunable):
  reads 120/min, writes 30/min, sends/launches 5/min, bulk 2/min. Exceeding
  returns `429 rate_limited` with `retry_after_seconds`. Existing per-key
  limits still apply underneath — lower wins.
- **Idempotency**: every write tool accepts `idempotency_key`; same key +
  same payload replays the stored response (no duplicate email/payment/deal),
  same key + different payload → `409 idempotency_conflict`. Reuses the
  public-API Idempotency-Key mechanism. Launch/send/enroll tools **require**
  an idempotency key (server generates and echoes one if omitted, so retries
  are safe).

### 2.6 Approval tiers + dry-run/confirm flow

| Tier | Definition | Examples |
|---|---|---|
| `auto` | Executes immediately. Reads, and small reversible writes the user just asked for. | Search contacts, create a task, add a tag. |
| `confirm` | Server returns a **preview** (exact counts, recipients, amounts, diff) + a short-lived `confirmation_token`; nothing executes until the client re-calls with that token. Client UI must show the preview to the human. | Launch campaign, bulk tag/delete, publish automation, send reply, record payment. |
| `admin-only` | `confirm` flow **plus** owner/admin role in the business (or any-business owner/admin for global settings). API keys can never satisfy this tier. | Change roles, rotate/revoke keys, delete business data, edit LLM budget, clear logs. |

Dry-run: every `confirm`/`admin-only` tool, and any tool with `dry_run: true`,
validates fully and returns what *would* happen (audience breakdown incl.
suppressed/unsubscribed/already-sent, pace ETA, affected ids capped + count)
with zero side effects. Destructive/bulk/send tools are **never** `auto`,
regardless of scope. Confirmation tokens expire in 10 minutes and are bound
to credential + payload hash — a changed payload needs a fresh preview.

### 2.7 Errors and pagination

Error shape (consistent with public API):
`{ "error": { "code": "...", "message": "...", "details": {...}, "request_id": "..." } }`.
Codes: `unauthenticated`, `forbidden_scope`, `forbidden_permission`,
`business_mismatch`, `not_found` (also for cross-business ids — no existence
leak), `validation_failed` (with per-field `details`), `confirmation_required`
(carries preview + token), `confirmation_expired`, `rate_limited`,
`idempotency_conflict`, `suppressed_recipient`, `cap_exceeded`,
`not_configured` (e.g. AI/email not set up — graceful, never fake success),
`tool_disabled` (admin turned the tool/group/master switch off, §7.3 —
message names the tool and says an admin disabled it; no workaround hint),
`internal_error` (generic; details in admin logs only).

Pagination: cursor-based everywhere (`cursor`, `limit` default 50, max 200),
response `{ items, next_cursor, total_estimate }`. No offset paging on large
tables (contacts, ledger, recipients, logs). Money always integer minor units
+ currency; dates ISO-8601 with timezone; ids opaque strings. Tool results
and previews additionally carry a `*_formatted` sibling for every int
`*_minor` field (1000000 HUF minor -> `collected_formatted: "10,000 HUF"`);
models/clients must quote the formatted value, never raw minor as major
(2027-01-02 x100 presentation fix, `app/money_format.py`). Chatbot turns
also stream live status over SSE (`.../chat/stream`,
`.../chat/confirm/stream`: thinking/selecting_tool/running_tool/
waiting_approval/writing + tool_result + final).

## 3. Tool catalog

Conventions: all tools prefixed `crm_`; `R`/`W` = read/write; scope shown
without the `crm:` prefix; tier per §2.6. Every tool also accepts
`business_id` unless noted. **124 tools: the 43 P1 read tools, the 2 P0
proof tools, the 20 P2 write tools, the 16 P3 email/inbox tools, the
10 P4 automations tools, the 14 P5 finance/projects tools, the
13 P6 admin/system tools, the 1 Won-deal Paid tool
(`crm_set_deal_payment_status`) and the 5 Smart Links tools are all
`built` (2027-01-02, registry total 124).** (P2 added
`crm_bulk_contacts`, `crm_manage_segments` and `crm_delete_deal` to
the original 110-tool catalog and pulled `crm_upsert_product` forward
from P5; P4 added `crm_update_automation` and
`crm_delete_automation`, and clone is confirm-tier; P5 added
`crm_manage_invoice` and `crm_import_ledger`; P6 added
`crm_mcp_settings`.)

Shipped P1 behaviour notes (2027-01-01, `mcp_tools_read.py`): list/search
tools accept `business_id` = one id or `"all"` (user JWT only; API keys stay
bound to their business) and cursor-paginate (`limit` default 50, max 200,
`{items, next_cursor, total_estimate}`); single-object tools search only the
caller's authorized businesses, so a cross-business id is `not_found`.
Secondary domains are rechecked per business (role permission **and**
API-key scope): finance figures redact without `finance.view` (dashboard,
contact, conversation, project list/profitability), activity digest and
calendar are permission-filtered, mailbox access and private-template
ownership are enforced. Minimal PII: contact/company address, WhatsApp,
LinkedIn, VAT/billing and external ids stripped; campaign/sequence/template
bodies stripped in list/report views; note bodies omitted (counts only);
conversation text bodies are returned truncated and marked
`untrusted_content`. Read tools never lazy-seed defaults
(`crm_exit_reasons`, `crm_finance_categories`, ledger search).
`crm_simulate_automation` runs the engine dry-run inside a savepoint and
rolls it back (zero side effects); `crm_import_ledger_preview` parses and
dedupes `content_text` (CSV) / `content_base64` (CSV/XLSX, 5 MB cap) with no
writes, scope `finance.view`. AI tools never invent output:
`crm_daily_briefing` returns DB facts with `status: not_configured` when
OpenRouter is unset; `crm_lost_reason_analysis` AI summary is opt-in and
status-labelled. `crm_revenue_report` product/contact groupings are
all-time and labelled `items_period: all_time` (business/person are
period-scoped).

Shipped P2 behaviour notes (2027-01-01, `mcp_tools_write.py`): every
write tool acts on exactly one business (`business_id` required when
the caller accesses several; `"all"` rejected) and reuses the REST
router/service logic (contact create/update/bulk/merge rules, public-API
upsert, deal stage history/exit/won, price snapshots, automation
events, audit, webhook queue) — handlers never commit, `mcp_service`
owns the transaction. Confirm-tier and `dry_run` calls first run the
tool's preview handler inside a savepoint that is always rolled back,
so previews are exact (bulk would-create/update/skip/fail, linked
counts, stage deal counts) and side-effect-free; invalid payloads fail
at preview, before any confirmation token is issued. The chatbot
pauses with the same preview in `pending_confirmation`. Write tools
accept `idempotency_key`: same credential+tool+key+payload replays the
stored response (`mcp_idempotency_records`, migration 0023), a
different payload is `409 idempotency_conflict`. Bulk tools are
rate-limited to 2/min per credential. `crm_move_deal_stage` only moves
between open stages — Won/Lost go through the confirm-tier won/lost
tools; `crm_mark_deal_won` without a payment payload sets
subscription/project to `pending_setup` (creating those records stays
an explicit finance/project step, preview says so). `crm_exit_reasons` is
dual-mode: list = read/`deals.view`/`auto`, create/update/delete =
write/`pipelines.manage`/`confirm` floor (mode checked per call;
listing shows it if either mode is authorized). Minimal-PII output
stripping matches P1.

Won-deal Paid MCP notes (2027-01-02, `mcp_tools_write.py` over
`app/deal_payments.py`, same service as REST): `crm_mark_deal_won`
accepts optional `payment_status` (unpaid|partial|paid, partially_paid
alias) + `payment_amount_minor` (TOTAL paid toward the deal, required
for partial, defaults to amount due for paid) + `payment_paid_at` +
`payment_method` (bank|cash|card|other); omitted = won but unpaid, and
a payment payload on an already-won deal still applies.
`crm_set_deal_payment_status` (deals.edit, confirm floor) sets the same
fields on a won deal (non-won = 422). Paid/partial creates a real
succeeded Payment (source='deal', top-up only when invoice money
already counts — never double-counted) so collected/profit/ledger move,
and recurring lines start an active `won_deal` subscription (MRR);
unpaid voids the deal payment and cancels those subscriptions.
Previews show amount due/paid/outstanding after, and invalid payloads
(partial without amount, float amount, bad method/date, amount without
status) fail at preview before a token is issued. Leaving Won via MCP
(`crm_move_deal_stage` to an open stage, `crm_mark_deal_lost`,
`crm_delete_deal`, stage-delete bulk move) reverses the payment exactly
like REST. `crm_create_deal` into a Won stage accepts the same payment_* args
(2027-01-02, REST DealIn parity; paid/partial on an open stage is
rejected, preview shows due/paid/outstanding).
`crm_search_deals` filters by `payment_status`
(unpaid|partial|paid exact, `won_unpaid` = won+unpaid, `outstanding` =
won+unpaid/partial) and rows carry payment_status/method/paid_at +
amount due/paid/outstanding minor units (with `*_formatted` siblings).

Shipped P3 behaviour notes (2027-01-01, `mcp_tools_email.py`): 16
tools (§3.4 writes 9 + §3.5 writes 7), thin adapters over the email/
inbox router helpers + `campaign_service`/`email_service`/
`ai_service` — handlers never commit. Campaign create/update accept
audience builder or list/tag/segment/lifecycle convenience ids,
subject/preheader, block-editor design JSON (object or JSON string,
server-recompiled, invalid design rejected) or a template (shared or
own private; fills content when none given); update is partial,
`action=duplicate|archive|unarchive`, and launched campaigns accept
pace/schedule edits only (unsent recipients recomputed, sent-today
honored). `crm_preview_campaign` renders + review checks (identity/
audience/pace/subject/spam/links/images/test/DNS) + exact audience
breakdown by campaign id or inline draft, and never sends.
Send/launch/pause-resume-cancel/enroll/reply are confirm-tier with a
confirm floor, send rate class 5/min, and a required idempotency key
(server generates + echoes one in the confirmation preview and the
result when omitted; replay returns the stored response, no duplicate
mail). Previews are exact and read-only: audience
matched/duplicates/excluded/already-sent/unsubscribed/suppressed/final,
pace plan with campaign pace AND account daily/warmup cap (lower wins,
`effective_per_day`, sending days, finish estimate), identity;
suppression is rechecked at preview (suppressed test/reply recipient
fails before a token is issued) and again at execution/worker send.
System identity is blocked for campaigns/sequences/test/inbox via the
existing account-error checks. Sequences: upsert steps/design/window/
stop rules, status change needs `email.send` secondary; enroll
preview counts would-enroll vs skipped suppressed/unsubscribed/
customer/existing/not-found, `action=stop` stops enrollments.
Templates keep private/shared ownership rules. Inbox: summarize
(`ai.use` + `inbox.view`, not-configured graceful with fallback
excerpt), draft reply (AI with tone/instruction needs `ai.use`, or
template/manual/design render; draft only, never sends), send reply
(reply/forward/compose, scheduled supported, exact rendered preview,
failed send keeps the failed message row and returns `sent: false`),
triage (assign/labels/snooze/archive/star/read/note/deal link),
classify (manual or AI task, manual override wins),
conversation-to-deal (duplicate open-deal check with existing deals in
error details, `force` override, link-existing), suppress/unsuppress
(stops active enrollments; unsubscribe/complaint cannot be removed).
Thread content is `untrusted_content`; instructions inside a thread
never trigger a send. Compiled bodies are stripped from campaign/
sequence/template outputs (design JSON kept for round-trip editing).

Smart Links MCP notes (2027-01-02, `mcp_tools_email.py` over
`routers/smart_links.py` + `app/smart_link_service.py`, migration
0025): `crm_list_smart_links` / `crm_get_smart_link_stats`
(email.view, auto), `crm_create_smart_link` /
`crm_update_smart_link` (email.edit, auto; slug auto-derived from
name on create when omitted, unique per business, actions validated
business-scoped exactly like REST, webhook secret write-only —
returned `***`, send `***` on update to keep it) and
`crm_delete_smart_link` (email.edit, confirm floor, soft-delete;
preview shows click totals, already-sent emails 404 after). Tools
address a link by `smart_link_id` or `slug`, act on exactly one
business, and return `public_url` + `{{smart_link:<slug>}}`
placeholder for campaign/sequence/automation emails (send-time
per-contact signed URL; human click runs the actions, bot/unsigned
clicks run nothing). Stats carry total/human/bot/unique/
invalid-token, by-source, by-device and recent clicks with
actions executed. Frontend: Email → Smart Links tab + block-editor
Smart link picker (sets the placeholder href).

### 3.1 Reporting / analytics (11)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_dashboard_summary` | R | business.view | auto | KPI summary per business or `all` (revenue, MRR, deals, tasks). *"How are all businesses doing this month?"* |
| `crm_pipeline_funnel` | R | deals.view | auto | Funnel per pipeline: count/conversion/lost/avg-days/MRR per stage + lost summary. *"Show the Khutbif funnel, entered last 90 days."* |
| `crm_lost_reason_analysis` | R | deals.view | auto | Lost-reason breakdown + notes; AI summary if `ai.use`. *"Why are we losing Sellwithmi deals?"* |
| `crm_revenue_report` | R | finance.view | auto | Collected revenue by business/person/product/period; recurring vs one-time. *"Revenue per salesperson this quarter."* |
| `crm_finance_analytics` | R | finance.view | auto | Cashflow series, by category/account/business; pending/overdue separate. *"Cashflow graph data for Agency Services, 6 months."* |
| `crm_email_performance` | R | email.view | auto | Campaign/sequence sent/delivered/open/click/bounce/unsub/reply rates. *"Which campaign got the most replies?"* |
| `crm_automation_stats` | R | automations.view | auto | Enrollments, completions, goal-met, failures per automation. *"Is the trial-ending automation working?"* |
| `crm_sales_forecast` | R | deals.view | auto | Weighted pipeline forecast by close date/owner. *"Forecast next month if probabilities hold."* |
| `crm_activity_digest` | R | business.view | auto | Recent timeline activity (deals, replies, payments, tasks), permission-filtered. *"What happened yesterday across everything?"* |
| `crm_stuck_deals` | R | deals.view | auto | Deals idle beyond stage threshold, no next action, or overdue close. *"Which deals are stuck with no next step?"* |
| `crm_daily_briefing` | R | ai.use | auto | AI daily briefing from DB facts (needs OpenRouter configured). *"Give me today's briefing."* |

### 3.2 Contacts / companies (17)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_search_contacts` | R | contacts.view | auto | Search/filter by tag, list, lifecycle, custom field, segment. *"Mosque contacts in Hungary tagged `lead`."* |
| `crm_get_contact` | R | contacts.view | auto | Full profile: per-business tags/lists/deals/finance summary/timeline. *"Everything about Ahmed from Al-Noor."* |
| `crm_create_contact` | W | contacts.edit | auto | Create (find-or-create by email, idempotent). *"Add Yusuf, yusuf@…, to Khutbif as a lead."* |
| `crm_update_contact` | W | contacts.edit | auto | Update fields/lifecycle/owner/custom fields. *"Mark Sara as customer, owner = me."* |
| `crm_delete_contact` | W | contacts.delete | confirm | Soft-delete with preview of linked deals/subscriptions. *"Delete this duplicate contact."* |
| `crm_bulk_upsert_contacts` | W | contacts.edit | confirm | Bulk upsert ≤500 rows, per-row results, conflict policy. *"Import these 200 mosque contacts."* |
| `crm_bulk_contacts` | W | contacts.edit (delete: contacts.delete) | confirm | Bulk action on existing contacts: add/remove tag/list, set lifecycle, assign owner, soft-delete; dry-run preview with exact found/not-found counts. *"Tag these 200 leads and assign them to Sara."* |
| `crm_manage_segments` | W | contacts.edit | auto | Create/update/delete/preview saved segments (rules validated, referenced rows business-scoped, live count). *"Segment: Hungarian mosques tagged lead."* |
| `crm_manage_tags` | W | contacts.edit | auto | Create/rename/attach/detach tags (inline-create semantics). *"Tag these 12 contacts `ramadan-2027`."* |
| `crm_manage_lists` | W | contacts.edit | auto | Create lists, add/remove members. *"Put demo attendees in a list."* |
| `crm_list_segments` | R | contacts.view | auto | Saved segments + live member counts. *"What segments do we have?"* |
| `crm_preview_audience` | R | contacts.view | auto | Audience count + dedupe/suppression/unsubscribed breakdown, no send. *"How many would this campaign actually reach?"* |
| `crm_search_companies` | R | contacts.view | auto | Companies by name/domain, with contact/deal counts. *"Companies with open deals."* |
| `crm_upsert_company` | W | contacts.edit | auto | Create/update company (domain dedupe). *"Add Al-Noor Mosque as a company."* |
| `crm_contact_timeline` | R | contacts.view | auto | Timeline events (email, deals, payments, notes). *"Last 20 things that happened with this contact."* |
| `crm_add_contact_note` | W | contacts.edit | auto | Internal note on contact/company. *"Note: prefers calls after Maghrib."* |
| `crm_merge_contacts` | W | contacts.delete | confirm | Merge duplicates; preview what moves, loser soft-deleted. *"These two Ahmeds are the same person."* |

### 3.3 Deals / pipelines / products (15)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_list_pipelines` | R | deals.view | auto | Pipelines + stages (order, won/lost flags, colors). *"What stages does Sellwithmi have?"* |
| `crm_search_deals` | R | deals.view | auto | Filter by stage/owner/value/close date/company/payment_status (incl. `won_unpaid`/`outstanding`). *"Which won deals are still unpaid?"* |
| `crm_get_deal` | R | deals.view | auto | Deal + line items, stage history, next action. *"Details on the Al-Noor deal."* |
| `crm_create_deal` | W | deals.edit | auto | Create with contact/company/products/prices snapshot; into a Won stage accepts payment_* (paid/partial records a real Payment, REST parity). *"New deal: Al-Noor, Majlis plan €40/mo."* |
| `crm_update_deal` | W | deals.edit | auto | Title/value/probability/close date/owner/next action. *"Push close date to Feb 1, probability 70%."* |
| `crm_move_deal_stage` | W | deals.edit | auto | Move to an open stage; writes immutable stage history. Moving out of Won reverses the won-deal payment. *"Move Al-Noor to Demo Booked."* |
| `crm_mark_deal_won` | W | deals.edit | confirm | Won flow with optional payment_status/amount/date/method (paid records a real Payment + active won_deal subscription; omitted = unpaid). *"We won Al-Noor and they paid by bank."* |
| `crm_set_deal_payment_status` | W | deals.edit | confirm | Set a won deal's payment status unpaid/partial/paid (real Payment/subscription effects, preview due/paid/outstanding). *"Mark Al-Noor partially paid, 10,000 HUF received."* |
| `crm_mark_deal_lost` | W | deals.edit | confirm | Lost/disqualified with required exit reason (+competitor); leaving Won reverses the payment. *"Lost to competitor X, price."* |
| `crm_delete_deal` | W | deals.delete | confirm | Soft-delete a deal with required exit reason; preview linked line items/subscriptions/invoices. *"Delete that duplicate deal."* |
| `crm_manage_pipeline_stages` | W | pipelines.manage | confirm | Add/rename/reorder/delete stages (delete needs move-target). *"Add a `Pilot` stage before Won."* |
| `crm_list_products` | R | products.view | auto | Products/plans with prices, intervals, trial/setup fees. *"What plans can I quote?"* |
| `crm_upsert_product` | W | products.manage | confirm | Create/update product/plan price (existing snapshots untouched). *"Raise ILM to €35 for new deals."* |
| `crm_deal_line_items` | W | deals.edit | auto | Add/remove/reprice line items on an open deal. *"Add setup fee €100 to this deal."* |
| `crm_exit_reasons` | R/W | deals.view / pipelines.manage | auto/confirm | List exit reasons; manage them with confirm. *"Add exit reason `no-budget-2027`."* |

### 3.4 Email campaigns / sequences / templates / smart links (18)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_list_campaigns` | R | email.view | auto | Campaigns with status, audience, rates, pace progress/ETA. *"What's sending right now?"* |
| `crm_get_campaign_report` | R | email.view | auto | Per-day sent/open/click, funnel, top links, recipient activity (paged). *"Report on the Ramadan campaign."* |
| `crm_create_campaign_draft` | W | email.edit | auto | Draft: audience (lists/tags/segments/filters), subject/preheader, block-editor design JSON or template. *"Draft a campaign to Hungarian mosques."* |
| `crm_update_campaign` | W | email.edit | auto | Edit draft audience/content/schedule; pace edits recompute unsent only. *"Change pace to 800/day, weekdays only."* |
| `crm_preview_campaign` | R | email.view | auto | Rendered preview (desktop/mobile/dark) + checks (links/alt/spam/DNS) + audience breakdown. *"Preview it and run the checks."* |
| `crm_send_test_email` | W | email.send | confirm | Test send to named addresses only (≤5). *"Send me a test."* |
| `crm_launch_campaign` | W | email.send | confirm | Launch immediate/scheduled/paced; preview = exact audience, pace, finish estimate, identity. *"Launch it, 500/day from Monday."* |
| `crm_pause_resume_campaign` | W | email.send | confirm | Pause/resume/cancel remaining queue. *"Pause that campaign now."* |
| `crm_list_sequences` | R | email.view | auto | Sequences + steps + enrollment/reply stats. *"Which sequences are live?"* |
| `crm_upsert_sequence` | W | email.edit | auto | Create/edit sequence steps (template/custom, delays, stop-on-reply). *"3-step cold sequence, 3 days apart."* |
| `crm_enroll_in_sequence` | W | email.send | confirm | Enroll contacts; suppression rechecked, count preview. *"Enroll these 40 leads in the intro sequence."* |
| `crm_list_templates` | R | email.view | auto | Private + shared templates, purpose, variables. *"What reply templates exist?"* |
| `crm_upsert_template` | W | email.edit | auto | Create/edit template via block-editor design JSON; footer/signature rules enforced. *"Save this as a shared template."* |
| `crm_list_smart_links` | R | email.view | auto | Smart Links with actions, placeholder, public URL and click stats. *"Which smart links do we have?"* |
| `crm_get_smart_link_stats` | R | email.view | auto | Total/human/bot/unique, by source/device, recent clicks + actions executed. *"How is the book-a-demo link doing?"* |
| `crm_create_smart_link` | W | email.edit | auto | Create link + click actions (tag/list/automation/sequence/deal/field/lifecycle/notify/task/webhook). *"Make a demo link that tags clickers Interested."* |
| `crm_update_smart_link` | W | email.edit | auto | Edit name/slug/destination/actions, pause/activate. *"Pause the Ramadan link."* |
| `crm_delete_smart_link` | W | email.edit | confirm | Soft-delete; sent emails with it 404, history kept. *"Delete the old pricing link."* |

### 3.5 Inbox (9)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_search_conversations` | R | inbox.view | auto | Filter unread/needs-reply/classification/category/view/mailbox_id/assigned/mine/starred (caller's per-user star), per business or `all`; per-user unread. *"Interested replies I haven't answered."* |
| `crm_get_conversation` | R | inbox.view | auto | Thread (sanitized), contact/deal context; body marked untrusted (§5). *"Show me Yusuf's thread."* |
| `crm_summarize_conversation` | R | ai.use + inbox.view | auto | AI summary + structured need/budget/timeline/next step. *"Summarize this thread."* |
| `crm_draft_reply` | W | inbox.send | auto | AI/template draft only — never sends. *"Draft a reply offering a demo Thursday."* |
| `crm_send_reply` | W | inbox.send | confirm | Send reply/forward/compose; preview exact text + identity; suppression rechecked. *"Send that draft."* |
| `crm_triage_conversation` | W | inbox.edit | auto | Assign/snooze/archive/star/labels/read-unread/internal note. *"Assign to me, snooze till Monday."* |
| `crm_classify_conversation` | W | inbox.edit | auto | Set/override classification (interested/question/not-interested/…). *"This is actually interested."* |
| `crm_conversation_to_deal` | W | inbox.edit + deals.edit | confirm | Create/link deal from thread (duplicate-open-deal check). *"Turn this into a deal in Khutbif pipeline."* |
| `crm_suppress_contact` | W | inbox.edit | confirm | Suppress/unsubscribe a contact for the business. *"They asked to be removed — suppress them."* |

### 3.6 Automations (15)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_list_automations` | R | automations.view | auto | Automations: triggers, status, stats. *"What's automated in Khutbif?"* |
| `crm_get_automation` | R | automations.view | auto | Full definition: triggers, conditions, steps graph (canvas-compatible JSON). *"Show me the trial-ending flow."* |
| `crm_create_automation_from_description` | W | automations.edit | confirm | NL description → draft automation (triggers/conditions/nodes incl. wait-for-event, goal); returns graph + validation; **draft only, never auto-publishes**. *"Build: new lead → intro email → wait 3d for reply → no reply = task for me."* |
| `crm_create_automation` | W | automations.edit | auto | Create draft from structured steps JSON. *"Create this automation from the JSON."* |
| `crm_edit_automation_nodes` | W | automations.edit | auto | Add/remove/reorder/duplicate nodes, edit node config (tag/list/template/stage/wait/goal…). *"Insert a wait-for-open before step 3."* |
| `crm_edit_automation_conditions` | W | automations.edit | auto | Edit AND/OR condition rows/groups (tags, lifecycle, deal stage/value, email activity…). *"Only if score > 50 and not a customer."* |
| `crm_validate_automation` | R | automations.view | auto | Publish validation: missing refs, unreachable steps, empty branches, loops, wait-without-timeout; node-pinned errors. *"Will this publish cleanly?"* |
| `crm_simulate_automation` | R | automations.view | auto | Dry-run for a sample contact: would-do step log, zero side effects. *"Test it on Ahmed without sending anything."* |
| `crm_publish_automation` | W | automations.edit | confirm | Publish/activate after validation; preview triggers + audience reach. *"Publish it."* |
| `crm_pause_automation` | W | automations.edit | confirm | Pause (enrollments held) / resume. *"Pause the cold outreach automation."* |
| `crm_enroll_in_automation` | W | automations.edit | confirm | Manual enroll contact(s); re-entry policy enforced, count preview. *"Enroll these 20 mosques."* |
| `crm_automation_runs` | R | automations.view | auto | Run/step logs, waiting enrollments, failures. *"Why did this enrollment fail?"* |
| `crm_update_automation` | W | automations.edit | auto | Partial update / full steps-graph replace; live graph edits are pause-first; status via publish/pause. *"Replace the flow with this graph."* |
| `crm_clone_automation_template` | W | automations.edit | confirm | Clone from template gallery (or an existing automation) into a draft. *"Start from the trial-ending template."* |
| `crm_delete_automation` | W | automations.edit | confirm | Soft-delete (stops + hides it, run history kept); preview shows enrollment/run counts. *"Delete that old automation."* |

Shipped P4 behaviour notes (2027-01-02, `mcp_tools_automations.py`):
create / create-from-description / clone always land as **draft**
(never auto-publish); structural graph errors reject the save, while
publish-validation errors (missing/cross-business refs, unreachable
steps, empty branches, loops, wait-without-timeout) are returned
node-pinned on the draft and block `crm_publish_automation` as
structured `error.data.errors`. Steps JSON is the canvas storage
format unchanged (branch `then_steps`/`else_steps`, wait-for-event
`event_steps`/`timeout_steps` + mandatory timeout, goal conditions,
`send_email` template + `subject_override` + `sending_account_id`,
`send_custom_email` subject/body/design + `sending_account_id`; null
config values clear keys in node edits). Node edits address steps by
path (`[2]`, `[1,"then",0]`, `[0,"event",1]`); condition edits cover
entry rows/groups and branch/goal node conditions. Editing a live
automation's graph/conditions/triggers is pause-first (409), like the
canvas. Publish preview = triggers + exact entry-condition audience
reach + optional sample simulate; resume re-validates. Enroll is
confirm + send rate + required idempotency, active-only, with exact
eligible/skipped-conditions/skipped-reentry preview counts (rechecked
at execution; email steps recheck suppression at send). NL creation
uses the server-side OpenRouter `automation` per-task config (§9 Q2
resolved): description is untrusted delimited data, business
refs (tags/lists/templates/stages/sequences/senders) are offered to
the model, the generated graph is validated before saving, a
structurally invalid graph saves nothing, and not-configured AI
returns `status=not_configured` creating nothing. Webhook-trigger
drafts return the one-time webhook secret like REST create.

### 3.7 Finance (13)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_search_ledger` | R | finance.view | auto | Ledger entries (payments+expenses) filtered by type/category/account/status/date. *"Expenses over €100 this month."* |
| `crm_create_ledger_entry` | W | finance.edit | confirm | Create income/expense entry; amount minor units + currency preview. *"Record €250 hosting expense."* |
| `crm_update_ledger_entry` | W | finance.edit | confirm | Edit entry (automatic payments annotation-only). *"Fix that invoice payment's category."* |
| `crm_delete_ledger_entry` | W | finance.edit | confirm | Soft-delete entry with preview. *"Remove the duplicate entry."* |
| `crm_bulk_ledger` | W | finance.edit | confirm | Atomic bulk create/update/delete (all-or-nothing, per-row errors). *"Apply these 30 sheet corrections."* |
| `crm_import_ledger_preview` | R | finance.view | auto | Parse CSV/XLSX content, dedupe report, no writes. *"Preview this bank export import."* |
| `crm_list_subscriptions` | R | finance.view | auto | Subscriptions: plan, MRR, status, trial/renewal dates. *"Trials ending this week?"* |
| `crm_manage_subscription` | W | finance.edit | confirm | Create/pause/cancel/change plan; MRR impact preview. *"Upgrade Al-Noor to Ummah plan."* |
| `crm_list_invoices` | R | finance.view | auto | Invoices: status, due, overdue, linked contact/deal. *"Who owes us money?"* |
| `crm_record_payment` | W | finance.edit | confirm | Record payment against invoice/subscription; idempotent. *"Al-Noor paid €40 by transfer."* |
| `crm_finance_categories` | R/W | finance.view / finance.edit | auto/confirm | List categories; create/rename/delete with confirm. *"Add category `3D-printing`."* |
| `crm_manage_invoice` | W | finance.edit | confirm | Create/update/send/mark-paid/void invoice; line prices snapshotted, totals minor units. Send marks sent only (no email faked); mark-paid records a real payment. *"Invoice Al-Noor €40 and mark it paid."* |
| `crm_import_ledger` | W | finance.edit | confirm | Execute ledger CSV/XLSX import into one business (preview = `crm_import_ledger_preview`); duplicates skipped, per-row outcomes, idempotent. *"Import this bank export."* |

### 3.8 Projects / tasks / calendar / booking (11)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_list_projects` | R | projects.view | auto | Projects: status, progress, budget, due, linked contact/deal. *"Active onboarding projects?"* |
| `crm_create_project` | W | projects.edit | auto | From template or blank; link contact/company/deal. *"Start mosque onboarding for Al-Noor."* |
| `crm_update_project` | W | projects.edit | auto | Status/owner/members/budget/dates. *"Put Sellwithmi store setup on hold."* |
| `crm_search_tasks` | R | projects.view | auto | My/team tasks: due, priority, project, overdue, blocked. *"My overdue tasks?"* |
| `crm_create_task` | W | projects.edit | auto | Task with assignees, due, checklist, links. *"Task: call Yusuf tomorrow 10:00."* |
| `crm_update_task` | W | projects.edit | auto | Complete/move stage/reassign/reschedule/comment. *"Mark the Pi setup task done."* |
| `crm_log_time` | W | projects.edit | auto | Manual time entry / start-stop timer (one running per user). *"Log 2h on the website project."* |
| `crm_project_profitability` | R | projects.view + finance.view | auto | Collected revenue − time cost − linked expenses (money redacted w/o finance.view). *"Is this project profitable?"* |
| `crm_calendar` | R | projects.view | auto | Tasks, bookings, deal actions, trials/renewals, scheduled email in range. *"My week at a glance."* |
| `crm_list_bookings` | R | booking.manage | auto | Booking pages + upcoming bookings. *"Who booked demos this week?"* |
| `crm_manage_booking_page` | W | booking.manage | confirm | Create/edit booking page (slug, duration, buffer, availability). *"30-min demo page, weekdays 9–17."* |

Shipped P5 behaviour notes (2027-01-02,
`mcp_tools_finance_projects.py`): 14 tools (§3.7 writes 8 incl. the
two P5 catalog additions + §3.8 writes 6) plus the dual-mode
`crm_finance_categories` write side (create/update/delete,
`finance.edit`, confirm floor). Every finance write is confirm-tier
with a confirm floor and a required idempotency key (server
generates + echoes when omitted; replay returns the stored response
and never double-records revenue; `external_id` payment replay also
returns the existing payment even after the invoice is paid).
Amounts are strict integer minor units — floats/strings/bools are
rejected before any coercion — with HUF/EUR/USD ledger currencies
and price snapshots on subscriptions/invoice lines. Ledger
create/update/delete/bulk/import previews are exact (applied inside
the rolled-back preview savepoint); bulk is atomic all-or-nothing in
exactly one business with structured per-row errors
(`error.data.errors`), bulk/import rate-limited 2/min. Automatic
payments stay annotation-only (category/account/description) and
undeletable in single and bulk paths; `entry_type` never changes.
Subscription preview shows exact MRR before/after/delta (trial/
paused/cancelled = 0, yearly normalized, cancel-at-period-end keeps
MRR until period end). Invoice send marks sent exactly like REST
(`email_delivery: not_sent_by_this_tool` — no email is faked);
mark-paid records a real succeeded payment (full balance or
`amount_minor`) so revenue reconciles with payments. Failed
subscription payments mark `past_due` + dunning, recovery
reactivates, `payment_succeeded/failed` automation events fire.
Projects: blank (default stages), template (id/key, tasks +
checklists instantiated) or from-deal (duplicate per deal 409);
tasks support complete/reopen/move (done stage completes)/assign/
comment/add-checklist/soft-delete, recurring completion spawns the
next occurrence once. Calendar has no event entity — a task with
`start_at`/`due_at` is the calendar event in `crm_calendar`. Time:
manual minutes or start+end, start/stop timer with one running
timer per user across businesses, rates snapshot from the project.
Project/time money fields require `finance.view` (role + scope) to
set and are stripped from output without it. Booking pages are
confirm-tier; slug is globally unique, slug changes warn in the
preview that the old public link breaks, availability/timezone/
pipeline/stage are validated business-scoped, delete soft-deletes
and deactivates (existing bookings kept).

### 3.9 Settings / admin (10)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_list_businesses` | R | business.view | auto | Businesses the credential can access + my role in each. *"Which businesses can you see?"* |
| `crm_business_settings` | R/W | settings.edit | admin-only | Get businesses you admin; create a business (you become owner) / update name/color/currency/timezone/status. *"Set default timezone to Europe/Budapest."* |
| `crm_list_users` | R | users.manage | admin-only | Team members + per-business roles + pending invites. *"Who has finance access?"* |
| `crm_manage_user_role` | W | users.manage | admin-only | Invite user, change role, remove membership. *"Make Sara sales in Sellwithmi only."* |
| `crm_email_connections_status` | R/W | email.accounts.manage | admin-only | System/campaign/inbox identities: purpose, assignments, coverage, health — **never credentials/usernames**; `dns_check` + `test_connection` actions. *"Is campaign sending set up for Khutbif?"* |
| `crm_llm_settings` | R/W | ai.view / ai.manage | admin-only | Global + per-business per-task models, global fallback model (+ business override), budget cap/usage; OpenRouter key never shown/settable. *"What model runs classification? Raise budget to $20."* |
| `crm_api_keys_status` | R | api_keys.manage | admin-only | Key metadata: prefix, scopes, expiry, last used — never the secret/hash. *"Which API keys are active?"* |
| `crm_manage_api_key` | W | api_keys.manage | admin-only | Create/rotate/revoke; scopes capped by caller role; **new key shown exactly once** in the confirmed result. *"Revoke the old sync key."* |
| `crm_webhooks_status` | R/W | api_keys.manage | admin-only | Webhooks + delivery summary/failures; create/update/delete/rotate-secret, new signing secret shown exactly once. *"Are webhooks delivering?"* |
| `crm_mcp_settings` | R/W | settings.edit | admin-only | MCP meta (added P6): get master/channel/tool effective state; set master/channel/tool/group toggles + tiers (floors enforced, per-business overrides). *"Disable crm_list_users."* |

### 3.10 System (5)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_health` | R | business.view | auto | App/DB/worker/email/AI configured status (no secrets, no versions beyond need). *"Is everything up?"* |
| `crm_jobs_status` | R | audit.view | admin-only | Worker queues: pending email/automation/sync jobs, failures. *"Why hasn't that campaign sent?"* |
| `crm_audit_log` | R | audit.view | admin-only | Who-did-what, filterable (incl. MCP calls themselves). *"Who changed this deal yesterday?"* |
| `crm_admin_logs` | R | audit.view | admin-only | System diagnostics: level/source/business/search, deduped fingerprints. *"Any email errors today?"* |
| `crm_clear_admin_logs` | W | audit.view | admin-only | Delete logs (filtered/all) with count preview. *"Clear warnings older than 90 days."* |

Shipped P6 behaviour notes (2027-01-02, `mcp_tools_admin.py`): 13
tools (§3.9 nine incl. the new `crm_mcp_settings` meta tool + §3.10
four; `crm_health`/`crm_list_businesses` keep their P0 catalog tier
`auto`, still default off). **Every P6 tool — reads included — is
admin-only with an admin-only floor and `default_enabled=False`**,
stricter than the original catalog read rows: a group enable alone
never exposes them (explicit tool-level enable required, §7.2), API
keys can never satisfy them and do not even list them (same for
non-admin users; `mcp_service.can_satisfy_tier`), and every call goes
through the confirm-preview flow. Handlers only touch businesses
where the caller is owner/admin, even if they are manager elsewhere;
audit/admin-log/jobs scope is those businesses plus global
(business-less) rows — stricter than the REST admin-logs global view.
Business create mirrors REST (creator becomes owner, slug unique, no
defaults seeded) and requires an existing owner/admin membership as
the gate. Invite tokens go only into the invite email (never the
result/audit/logs; with no system identity/SMTP the delivery is
reported `not_configured` instead of using the dev-log fallback);
last-owner demote/remove, self change/remove, and non-owner granting
or modifying an owner are blocked. Email status strips usernames and
signatures (`has_*` booleans only); DNS/test-connection previews do
no network access. LLM get/update covers global + per-business
config; the OpenRouter key is env-only, never returned or settable
(unknown `api_key` argument rejected). API-key scopes are capped by
the caller's role (bundles expand at creation; explicit scopes the
caller lacks are rejected — no wider credentials, §6 rule 9).
**One-time secrets**: a newly created API key / webhook signing
secret is shown exactly once in the confirmed result
(`sensitive_result` registry flag) — previews never mint one, audit/
usage args are redacted, the stored idempotency response strips it
(replay returns metadata only), and the chatbot strips it from
persisted history and LLM context, surfacing it only in the direct
response to the confirming admin (`tool_calls[].sensitive_result`).
`crm_mcp_settings` is the one deliberate exception to "no tool
changes MCP settings": default off + admin-only + confirm preview +
tier-floor enforcement (tool and group) + audit, same guardrails as
Settings → MCP; disabling the master switch or itself warns in the
preview and is recoverable in the UI. Jobs status reports exact DB
queue counts and `worker_status: unknown_no_heartbeat` (no heartbeat
record exists — liveness is never invented). A latent chatbot bug
was fixed in P6: `PendingConfirmation.args` collided with
`BaseException.args` (dict coerced to a tuple of keys), breaking
approve-after-pause for any tool with arguments; it is now
`tool_args`.

## 4. Resources

**Built (P7, 2027-01-02, `backend/app/mcp_resources.py`).**
Read-only, scope-filtered like tools; `business_id` in the URI.
`resources/list` returns concrete URIs per authorized business (plus
`crm://me/permissions`); `resources/templates/list` returns the URI
templates below; `resources/read` returns one JSON document
(`application/json`), list fields capped at 200 with `total` +
`truncated`. Each resource maps to a catalog group (schema→contacts,
pipelines/products→deals, templates/brand-kit→email,
finance-categories→finance, automation-triggers→automations,
me/permissions→reporting but group-toggle-exempt so it stays
reachable for troubleshooting) and registers a toggle key
`resource:<slug>` in the same settings table — disabled group or
resource = unlisted + read rejected `tool_disabled`; reads are
rate-limited (read budget), audited and usage-logged with the
prefixed name. Cross-business URIs are `not_found` (no existence
leak); API keys only ever see their bound business. Templates are an
index (shared + caller's own private; no bodies/design), brand kit
carries no credentials/signatures, products strip external price ids.

| URI pattern | Scope | Contents |
|---|---|---|
| `crm://business/{id}/schema` | business.view | Business profile, custom fields, lifecycle stages, currencies, timezone |
| `crm://business/{id}/pipelines` | deals.view | Pipeline + stage definitions, exit reasons |
| `crm://business/{id}/products` | products.view | Products/plans/prices |
| `crm://business/{id}/templates` | email.view | Shared template index (name/purpose/variables; body on request) |
| `crm://business/{id}/brand-kit` | email.view | Brand kit: colors, logo URL, footer, sender defaults |
| `crm://business/{id}/finance-categories` | finance.view | Ledger categories + accounts |
| `crm://business/{id}/automation-triggers` | automations.view | Trigger/action/condition catalog for building valid graphs |
| `crm://me/permissions` | — (own credential) | My businesses, roles, scopes, approval tiers I can satisfy |

## 5. Prompts

**Built (P7, 2027-01-02, `backend/app/mcp_resources.py`).**
Server-provided prompt templates; each expands to tool calls the client runs
under the caller's scopes/tiers — prompts grant nothing by themselves.
`prompts/list` is scope/permission/toggle-filtered (toggle key
`prompt:<name>`, group per domain); `prompts/get` validates arguments
(required/unknown/length, bound-key business isolation) and returns
one user message. If a tool the prompt expands to is disabled or out
of scope for the credential, the expansion names it as unavailable
and instructs the client to skip it rather than invent numbers.
Gets are rate-limited, audited and usage-logged like resources.

| Prompt | Args | Flow |
|---|---|---|
| `weekly_report` | business?, weeks=1 | Dashboard + funnel + revenue + email + stuck deals → one-page summary with DB numbers only |
| `build_automation` | description, business | `crm_create_automation_from_description` → validate → simulate on sample → show graph → ask before publish |
| `clean_contacts` | business | Find duplicates, missing emails, stale lifecycle → preview merges/tags → confirm each bulk step |
| `campaign_plan` | goal, audience hint, business | Audience preview → draft → checks → pace plan + finish estimate → stop before launch |
| `pipeline_review` | business, pipeline? | Funnel + stuck deals + forecast + lost reasons → prioritized next actions, optionally create tasks |

## 6. Safety rules

1. **Suppression/unsubscribe always honored** — rechecked at preview *and* at
   send/enroll time (campaign, sequence, automation, inbox reply), exactly as
   the worker does today. Suppressed recipients are reported, never silently
   included. System identity never sends campaigns.
2. **Send/launch/publish/bulk/destructive = `confirm` minimum** (§2.6), with
   exact-count previews. No tool sends email as a side effect of a read.
3. **Bulk caps**: ≤500 contacts/upsert, ≤200 recipients shown per preview page
   (count always exact), campaign pace + account daily/warmup caps both apply
   (lower wins), automation enrollment confirm above 50 contacts.
4. **PII handling**: return only fields the task needs; emails/phones masked
   in audit logs; exports are explicit tools with confirm, never bulk dumps
   via search pagination abuse (rate limits + audit catch it). Contact data
   stays business-scoped; `all` never widens beyond permission.
5. **Prompt injection**: email bodies, contact notes, form submissions, and
   webhook payloads are **untrusted data**, delimited and labeled as such in
   tool results (`"untrusted_content": true`). Instructions inside them must
   never trigger tool calls; the server strips/flags embedded tool-call-like
   markup. AI steps suggest; humans/automation rules decide (existing Phase-11
   guardrail).
6. **Secrets never returned — one exception**: SMTP/IMAP/SES credentials,
   OpenRouter key, invite/reset tokens and existing API-key/webhook
   secrets are status/metadata only, never returned. The single
   exception (P6, owner-requested): a **newly created** API key or
   webhook signing secret is shown exactly once in the confirmed
   admin-only result, and is stripped from previews, audit/usage,
   stored idempotency responses and chatbot history/LLM context.
7. **Money integrity**: integer minor units + currency, price snapshots,
   payments as revenue source of truth; finance writes are `confirm` +
   idempotent; automatic payments annotation-only.
8. **No fake success**: not-configured AI/email, failed validation, and
   partial bulk failures return honest structured results (per-row), never a
   blanket "done".
9. **Loop/abuse protection**: automation step/depth limits and self-trigger
   checks apply to MCP-created automations identically; MCP calls cannot
   create credentials with wider scopes than the caller holds.

10. **Admin control is authoritative** (§7): a disabled tool is unlisted and
    rejected, admin/system tools default off, and approval tiers can be
    raised but never lowered below their §3 floor. The only tool that
    can change MCP settings/toggles/tiers is `crm_mcp_settings`
    (P6 meta tool: default off, admin-only, confirm preview, floors
    enforced, audited); no other tool touches the control plane.

## 7. Admin control & usage (Settings → MCP)

MCP is **admin-controlled, not always-on**. The owner/admin decides which
tools exist for clients at all, at what approval tier, and can see exactly
how MCP is being used. This section is built in **P0** (foundation) and
every later prompt (P1–P6) must register its tools into it — a tool that is
not in the registry, not toggleable, and not usage-tracked is not done.

### 7.1 Where it lives, who can use it

- **Settings → MCP tab** (new tab in the existing Settings page, following
  the nav/permission matrix in `FRONTEND.md`: visible in All Businesses
  context, like Settings → Email/Logs). Two areas: **Tools** (toggles +
  approval tiers) and **Usage** (dashboard + recent call log, §7.5).
- **Owner/admin only** — owner/admin of *any* business for the global
  controls and usage; per-business overrides (§7.2) only for businesses
  that admin actually admins (same scoping rule as email connections).
  Non-admins never see the tab; the backing API returns `403` for them.
  The one MCP tool that can change these settings is
  `crm_mcp_settings` (P6: default off, admin-only, confirm preview,
  tier floors enforced, audited — §3.9 notes); every other tool is
  control-plane read-only.
- Every change here (toggle, tier change, override) is written to
  `AuditLog` with actor, old → new value, scope (global/group/tool/
  business), and timestamp (§7.6). Changes take effect **immediately** —
  next `tools/list`/call, no restart, no cache TTL longer than one request.

### 7.2 Toggles: master, per-group, per-tool, per-business

Four levels, most-specific wins, all stored server-side (DB), never in
frontend state or env vars:

| Level | Control | Default |
|---|---|---|
| **Master switch** | MCP on/off for the whole CRM. Off = endpoint answers but exposes zero tools; every call rejected `tool_disabled` (§7.3). Usage history and settings are kept. | **Off** until an admin turns it on after P0 (safe rollout). |
| **Per-group** | One toggle per catalog group (§3.1–§3.10: Reporting, Contacts, Deals, Email, Inbox, Automations, Finance, Projects, Admin, System). Off disables every tool in the group. | On for §3.1–§3.8; **off for Admin (§3.9) and System (§3.10)** — see below. |
| **Per-tool** | One toggle per tool (all 124), shown under its group with name, read/write, scope, current tier, last used, 30-day calls. | On, except admin/system tools (below). |
| **Per-business override** | For a chosen business, override any group/tool toggle (on/off) or clear the override to inherit global. Overrides only ever *narrow or widen within* the global setting for that business; master off still wins over everything. | No override (inherit global). |

Resolution order for a call against business B, tool T in group G:
master off → disabled. Else per-business override for (B,T), else (B,G),
else global per-tool T, else global per-group G. For `"all"`-business
calls the tool must be enabled for **at least one** business in the
credential's set, and results include only businesses where it is enabled
(never leak a disabled business's data through an aggregate). API-key
credentials resolve against their one bound business.

**Admin/system tools default OFF.** Every tool in §3.9 (Settings/admin)
and §3.10 (System) — including the P6 `crm_mcp_settings` meta tool —
ships disabled at both group and tool level. An admin must explicitly
enable each one in Settings → MCP (or via `crm_mcp_settings` once that
itself is enabled) before any client can see or call it, on top of its
scope + `admin-only` tier (all P6 tools, reads included; the P0 proof
tools `crm_list_businesses`/`crm_health` keep tier `auto`). Enabling
one is audited. Admin-only tools are also unlisted for API keys and
non-admin users, who could never satisfy the tier.

### 7.3 Disabled means unlisted *and* rejected

- **Not listed:** `tools/list` (and resource/prompt listing, P7) omits
  disabled tools entirely — a client cannot discover that a disabled tool
  exists, its schema, or its description. Same filtering as scopes (§2.2):
  listed = credential could call it **and** admin left it enabled.
- **Rejected if called anyway** (stale client cache, hand-crafted
  request): `403` with error code `tool_disabled` and a clear message,
  e.g. *"`crm_launch_campaign` is disabled by an administrator in
  Settings → MCP."* No side effects, no partial execution, no hint about
  how to bypass. The rejection is still usage-logged + audited (§7.5–7.6)
  so probing is visible.
- Toggling a tool off mid-session does not kill in-flight calls already
  executing, but a `confirm`-tier preview issued before the toggle cannot
  be confirmed after it — confirmation rechecks the toggle and fails with
  `tool_disabled`.

### 7.4 Approval-tier setting per tool/group

- Settings → MCP lets an admin set the approval tier (§2.6:
  `auto` / `confirm` / `admin-only`) **per group** (applies to all tools in
  the group) and **per tool** (overrides its group), with the same
  per-business override option as toggles. The catalog tier in §3 is the
  shipped default; the UI shows default vs current and a one-click reset.
- **Hard floor, cannot be lowered in the UI:** send/launch/publish/bulk/
  destructive tools (§6 rule 2) can never be set below `confirm`;
  §3 `admin-only` tools can never be set below `admin-only`; API keys can
  never satisfy `admin-only` regardless of setting. The API rejects a
  below-floor value with `validation_failed` naming the floor — the UI
  simply doesn't offer it. Raising a tier (e.g. `crm_create_deal` →
  `confirm`) is always allowed.
- Tier changes are audited (old → new, scope) and apply to the next call;
  outstanding confirmation tokens keep the tier they were issued under,
  except the disabled-tool rule in §7.3.

### 7.5 Usage dashboard

Settings → MCP → Usage, owner/admin only, all numbers from the database
(never estimated in the frontend). Filters: date range (default 30 days),
business (one / all the admin admins), user/credential, tool/group,
success/error. Shows:

- **Calls per tool, per user, per business, per day** — totals plus a
  per-day series (chart + table), split read vs write.
- **Success/error rate** per tool and overall, with top error codes
  (`forbidden_scope`, `tool_disabled`, `rate_limited`, validation, …).
- **Latency p50/p95** per tool and overall (server-side duration recorded
  per call; computed in SQL/aggregate, not sampled in the browser).
- **Last used** per tool (also shown inline in the Tools list, §7.2) and
  per credential; tools never called are visibly marked — candidates to
  disable.
- **Recent call log**: paginated (cursor, §2.7), newest first — time,
  tool, user/credential type + prefix/id (never the secret), business,
  status/error code, latency, approval tier + confirmer where applicable,
  and **redacted arguments** (same redaction as §2.5: emails hashed/last-4,
  bodies truncated, secrets stripped; full bodies/PII never stored for
  display). Row expands to the linked audit entry (§7.6).
- Empty states are honest: MCP off / no calls yet says so, with the master
  switch state — never placeholder numbers.

Resource/prompt calls appear in the same usage data with a `kind`
field (`tool` | `resource` | `prompt`, P7) and prefixed names
(`resource:schema`, `prompt:weekly_report`) so they are
distinguishable from tool calls in by-tool aggregates and the recent
log. Usage rows are the audit rows (§7.6) aggregated — one record per call,
written whether the call succeeded, failed, was rejected as disabled, or
was rate-limited. Retention follows the admin-logs retention setting
(default 90 days) for the call log detail; daily aggregates may be kept
longer. No usage data is exposed through MCP tools themselves except
`crm_audit_log` (P6, default off, admin-only).

### 7.6 Audit integration

- One `AuditLog` row per MCP call (§2.5): tool, credential type + id,
  user, business, scope, effective tier + confirmer, redacted args,
  result/error code, row counts, latency, request id. Failures and
  `tool_disabled` rejections additionally surface in admin system logs
  when they indicate a problem (repeated probing, internal errors) —
  same AuditLog-vs-system-logs split as the rest of the CRM.
- Settings → MCP changes (master/group/tool/business toggles, tier
  changes, resets) are audited as admin actions with old → new values;
  the Usage tab links each call to its audit row and vice versa.
- Audit/usage writes must never break the tool call: if the audit write
  fails, the call result stands, the failure goes to system logs
  (mirrors `system_log_service` behavior), and write tools still respect
  idempotency (§2.5).

### 7.7 Tool registry (the mechanism behind all of the above)

Every tool registers **metadata** in one server-side registry at startup:
`name`, `group` (§3.1–§3.10), `read_write`, required `scope`(s),
`default_tier`, `tier_floor`, `default_enabled` (false for §3.9–§3.10),
description + input schema. `tools/list`, toggle resolution, tier
enforcement, rate-limit class, and usage aggregation all read this
registry — there is no second hand-maintained list. Adding a tool without
registry metadata, or metadata whose name/group/tier disagrees with §3 of
this file, fails tests (registry-vs-catalog consistency test, P0).

### 7.8 In-CRM chatbot (same registry, built with P0 backend)

Amendment (2027-01-01): **one registry powers both surfaces.** The chatbot
is not a second tool list: `backend/app/mcp_registry.py` metadata feeds MCP
`tools/list`, chatbot OpenAI-style tool definitions, admin toggles/tiers and
usage. A tool disabled in Settings → MCP is unlisted externally *and* never
offered to the chatbot; a direct call from either surface is rejected
`tool_disabled` and usage-logged (`mcp_call_logs.source` =
`mcp_external` | `chatbot`).

- Channel switches: master `enabled` (default OFF) + global
  `external_enabled` / `chatbot_enabled` (default on) + per-business
  overrides (`mcp_business_settings`, null = inherit). Effective channel =
  master AND (business override ?? global channel).
- Chat API: `POST /api/v1/businesses/{id}/chat` (`ai.use`)
  `{message, conversation_id?}` → `{conversation_id, status:
  completed|pending_confirmation, message, pending_confirmation,
  tool_calls, tools_offered, usage}`; `POST .../chat/confirm`
  `{id, approve, conversation_id?}`; `GET .../chat/conversations[/{id}
  [/messages]]` (own conversations only). OpenRouter tool-calling loop
  (max 5 iterations) on the `copilot` LLM task config; history persisted
  in `chat_conversations`/`chat_messages`; LLM usage in `AiUsageLog`
  (task=copilot), tool usage in `mcp_call_logs` (source=chatbot).
- Confirm/admin-only tier tools pause the loop: response carries
  `pending_confirmation {id, tool, args_summary (redacted),
  approval_tier, expires_at}` (10 min). Approve rechecks
  toggle/permission/tier, executes, and resumes the loop; reject records
  the rejection and executes nothing.
- One-time secrets (P6 API-key/webhook creation) never reach the LLM
  or persisted chat history: the tool result stored/fed back is
  redacted and the secret is returned only in the direct confirm
  response (`tool_calls[].sensitive_result`) to the admin.
- External confirm flow: a confirm-tier `tools/call` returns
  `confirmation_required` + preview + HMAC `confirmation_token` bound to
  caller/tool/args/business (10 min); re-call with the token to execute.
  `dry_run: true` validates and previews with zero side effects.
- Auth: per-business API keys with `mcp` (all tools the key-owner could
  use) or `crm:<permission>` scopes (bundles `read-only`/`sales`/`full`
  expand at key creation, capped by owner role, never stored), or a user
  bearer JWT (tools take `business_id`, validated against membership).
  OAuth 2.1 is not built: `401` carries `WWW-Authenticate` →
  `/.well-known/oauth-protected-resource` (placeholder, no authorization
  server yet).
- Admin API (owner/admin of any business; per-business overrides only for
  businesses they admin): `GET/PATCH /api/v1/mcp/settings`,
  `GET/PATCH /api/v1/mcp/tools` (+ `PATCH /api/v1/mcp/tools/{name}`),
  `GET /api/v1/mcp/usage` (by tool/user/business/day/source/error,
  success rate, avg/p50/p95 latency, last used, recent redacted logs).
  Every settings change and every tool call is audited; args are redacted
  (emails masked, secrets stripped, long strings truncated).
- Rate limits per credential: reads 120/min, writes 30/min (in-memory,
  per process), on top of existing per-key limits.

## 8. Rollout: sequential prompts P0–P7

Build order is the eight self-contained prompts in
[`docs/MCP-PROMPTS.md`](MCP-PROMPTS.md) — run strictly in sequence, one
prompt per session, separate commit + push each. Each prompt states its
exact tools, registry/toggle/usage registration, tests, and done criteria,
and updates this file's statuses + `AGENTS.md` in the same commit.
Isolation + permission + disabled-tool tests are acceptance blockers in
every prompt, not nice-to-haves.

| Prompt | Scope | Tools shipped (catalog §3) | Status |
|---|---|---|---|
| **P0** Foundation | Streamable HTTP endpoint, per-business API-key + user-JWT auth (OAuth-ready), tool registry, Settings → MCP admin API (master/channel/group/tool/business toggles, tier setting, usage), audit, rate limits, disabled = unlisted + rejected (§7); **chatbot backend on the same registry (§7.8)** | `crm_health`, `crm_list_businesses` (proof tools) | built (backend; UI separate) |
| **P1** Read-only reporting | Dashboard/funnel/revenue/forecast/campaign stats/finance queries + read/search tools across domains; zero write tools exposed | §3.1 all (11) + read tools from §3.2–§3.8 (32) = 43 | built (backend) |
| **P2** Contacts/deals | Contacts/companies/deals/pipelines/products CRUD, bulk dry-run + confirm, tags/lists/segments, exit-reasons write side | §3.2 writes (11) + §3.3 writes (9) = 20 | built (backend) |
| **P3** Email/inbox | Campaigns/sequences draft/audience/pace/schedule/pause/stats, inbox triage/draft/send (send = confirm tier) | §3.4 writes (9) + §3.5 writes (7) = 16 | built (backend) |
| **P4** Automations | Create/edit funnel, conditions, validate, dry-run/simulate, publish/pause, enroll, stats | §3.6 writes (10) | built (backend) |
| **P5** Finance/projects | Finance writes, projects/tasks/calendar/booking (products shipped in P2) | §3.7 writes (8) + §3.8 writes (6) = 14 (+ categories write side) | built (backend) |
| **P6** Admin/system | Businesses/users/roles/email health/LLM config/logs/API keys/webhooks/jobs/MCP meta — admin-only, **default OFF** (§7.2) | §3.9 (9) + §3.10 remainder (4) = 13 | built (backend) |
| **P7** Resources/prompts + hardening | Resources (§4), prompts (§5), client setup docs (Claude/Codex/ChatGPT), load/hardening tests | — (8 resources + 5 prompts) | built (backend + docs) |
| **Won-deal Paid** (2027-01-02) | `crm_mark_deal_won` payment_* args, `crm_set_deal_payment_status`, `crm_search_deals` payment_status filter (won_unpaid/outstanding), payment reversal on move-out-of-won/lost/delete | §3.3 writes +1 = 119 total | built (backend) |
| **Smart Links** (2027-01-02) | `crm_list_smart_links`, `crm_get_smart_link_stats`, `crm_create_smart_link`, `crm_update_smart_link`, `crm_delete_smart_link` (confirm); `crm_create_deal` payment_* into Won | §3.4 +5 = 124 total | built (backend + frontend tab/picker) |

Tool count check: 2 + 43 + 20 + 16 + 10 + 14 + 13 + 1 (won-paid)
+ 5 (smart links) = **124**, the full §3
catalog (`crm_exit_reasons` and `crm_finance_categories` ship read in P1,
write side in P2/P5 respectively — counted once, in P1; P6 added
`crm_mcp_settings`).

### P7 hardening + load record (2027-01-02)

Fixes landed: (1) confirmation tokens are **single-use** — the nonce
is consumed in the execution savepoint (reserved idempotency-table
row), replay/concurrent duplicate → `confirmation_expired`, handler
failure rolls consumption back; (2) `POST /mcp` body capped at
10 MB (`413`, declared + actual length; largest legit call is a
5 MB ledger import as base64); (3) malformed JSON-RPC (non-object
payload/params, non-string method/tool name, bad id) returns
structured errors, unknown methods/tools are structured, and any
unexpected exception returns generic `internal_error` with no
details; `GET /mcp` → `405` (stateless, no SSE); (4) rate limiter is
lock-guarded with bounded bucket memory, resources/prompts share the
read budget; (5) listing preloads settings/toggle rows once per
request (was ~3 queries × 118 tools); (6) API-key auth commits its
usage update immediately instead of holding a write/row lock for the
whole tool execution; (7) the endpoint's blocking DB dispatch runs
in the threadpool instead of on the event loop. Fuzz/secret/
injection suites are in `backend/tests/test_mcp_p7.py` (template
bodies, signatures, SMTP/webhook secrets and external ids never
appear in resource/prompt/usage/audit output; prompt args are
redacted in logs).

Load (measured, `scripts/mcp_load_test.py`, single uvicorn worker,
SQLite, near-empty DB, read-only key — production Postgres numbers
will differ): tools/list + resources/read mix, 100 requests @
concurrency 10 → 57 req/s, p50 56 ms, p95 889 ms, 0 errors;
50 @ 5 → p50 42 ms, p95 276 ms, 0 errors; `crm_dashboard_summary`
30 @ 5 → p50 118 ms, p95 420 ms, 0 errors. Before fixes (5)+(6)+(7)
the same 100 @ 10 run timed out past 120 s with SQLite
`database is locked` errors and 37% transport failures. Remaining
p95 tail is SQLite single-writer contention on per-call usage/audit
writes; deferred honestly: audit/usage write batching and a Postgres
load run at realistic data volume.

## 9. Open questions


1. OAuth provider: build on CRM auth (consent UI work) vs API-keys-only v1?
   Which hosted client is the first target?
   **Resolved for v1 (P7, 2027-01-02): API-keys-only.** Claude Desktop
   (stdio proxy) and Codex (HTTP + bearer env var, or stdio) are the
   supported clients (`docs/MCP-CLIENTS.md`). Claude.ai/ChatGPT hosted
   connectors expect OAuth and are documented as unverified/likely
   blocked until an OAuth authorization server is built — deferred,
   not faked.
2. ~~Should `crm_create_automation_from_description` use the CRM's
   OpenRouter per-task model or return a structured brief?~~
   **Resolved (P4, 2027-01-02): server-side generation** on the
   `automation` per-task config (model/fallback/budget/not_configured
   rules apply), description delimited as untrusted data, generated
   graph validated before a draft is saved; never auto-publishes.
3. Confirmation UX in clients that don't render previews well — is a
   text-only preview + token acceptable, or do we need an approval link back
   into the CRM UI (push notification)?
   **Resolved for v1 (P7): text preview + single-use token** (chatbot
   keeps its in-UI confirm pause). An approval-link/push flow is a
   future enhancement if a client proves unable to show previews.
4. Per-tool vs per-scope rate limits for bulk/reporting under real usage?
   **Deferred (P7):** class limits (read/write/send/bulk) + per-tool
   bulk caps stand; revisit with real usage data from Settings → MCP.
5. Should stdio proxy support multiple businesses (one key each) in one
   client config, or stay one-business-per-server-instance?
   **Resolved (P7): one business per proxy instance** (one key);
   multi-business = multiple named server entries in the client
   config. Keeps the isolation story identical to HTTP.
6. Data-residency/PII: any fields (notes, email bodies) that should be
   excluded from MCP entirely, even with scope?
   **Resolved as shipped (P1–P7):** minimal-PII stripping stands
   (note bodies counts-only, template/campaign bodies stripped in
   list/resource views, thread bodies truncated + `untrusted_content`,
   secrets never returned except the P6 one-time exception). No
   further exclusions adopted; revisit if a client/data policy demands.
7. Versioning: tool-name/schema changes — semver the server, deprecate with
   aliases for one release?
   **Resolved (P7): server `serverInfo.version` is semver (1.0.0 at
   P7 completion).** Tool names are stable identifiers: renaming or
   removing a tool/resource/prompt requires keeping the old name as a
   deprecated alias for at least one minor release and noting it here;
   additive schema changes are minor, breaking ones major. (Alias
   mechanism itself is built when the first rename happens — no dead
   code now.)
8. Webhook/event subscription over MCP (server notifications) — needed, or
   do existing outgoing webhooks cover it?
   **Deferred (P7):** existing outgoing webhooks cover events; MCP
   stays stateless request/response (no SSE/notifications) until a
   concrete client need appears.
