# MCP.md — Model Context Protocol Design (Living Document)

> **Status: DESIGNED, NOT BUILT.** No MCP server exists yet. This file is the
> design contract for building one. Nothing here may be described to users as
> available until its status below moves to `built` and tests pass.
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
MCP status is `designed` for everything until the sequential prompts
**P0–P7** in [`docs/MCP-PROMPTS.md`](MCP-PROMPTS.md) ship (§8). Each prompt
updates the rows it touches to `built` in its own commit.

| CRM module (source) | CRM status | MCP status | Prompt (`MCP-PROMPTS.md`) |
|---|---|---|---|
| MCP foundation: endpoint, auth, registry, Settings → MCP admin tab, usage (§7) | — | designed | P0 |
| Multi-business + global dashboard, funnel/insights (`analytics.py`, Dashboard) | built | designed | P1 |
| Contacts/companies/tags/lists/segments/custom fields (`contacts.py`) | built | designed | P1 (read), P2 (write) |
| Pipelines/deals, stage history, exit reasons (`deals.py`) | built | designed | P1 (read), P2 (write) |
| Products/plans/prices (`deals.py`) | built | designed | P1 (read), P5 (write) |
| Email campaigns, paced sending, audience builder (`email.py`) | built | designed | P1 (read), P3 (write/send) |
| Sequences, templates, block editor, brand kit (`email.py`, `email_design.py`) | built | designed | P1 (read), P3 (write) |
| Inbox, classification, AI summary, add-to-pipeline (`inbox.py`) | built | designed | P1 (read), P3 (write/send) |
| Visual automations: canvas, conditions, wait-for-event, goal (`automations.py`) | built | designed | P1 (read/validate/simulate), P4 (write/publish) |
| Finance ledger/subscriptions/invoices/payments/expenses, import (`finance.py`, `finance_ledger.py`) | built | designed | P1 (read), P5 (write) |
| Projects/tasks/calendar/booking (`projects.py`, `productivity.py`) | built | designed | P1 (read), P5 (write) |
| Email connections: system/campaign/inbox identities (`email_connections.py`) | built | designed (status only) | P6 |
| LLM settings per task, AI usage/budget (`ai.py`) | built | designed | P6 |
| API keys/webhooks, public API (`public_api.py`) | built | designed (metadata only) | P6 |
| Roles/permissions (`permissions.py`, `docs/PERMISSIONS.md`) | built | designed | P6 |
| Admin logs + audit log (`admin_logs.py`, `audit.py`) | built | designed | P0 (audit/usage), P6 (tools) |
| MCP resources + prompts (§4–§5), client setup, hardening | — | designed | P7 |

## 2. Architecture

### 2.1 Transports

| Transport | Endpoint / command | Audience | Notes |
|---|---|---|---|
| **Streamable HTTP** (primary) | `POST /mcp` on the backend (same FastAPI app, behind the existing nginx/Caddy proxy) | Hosted clients (Claude.ai connectors, remote agents) | Stateless JSON-RPC per MCP spec; SSE only if server-initiated notifications are added later. TLS required in prod; never expose on plain HTTP except localhost dev. |
| **stdio** (local) | `python -m app.mcp_stdio` (planned entrypoint) | Local clients (Claude Desktop, Codex, Cursor) on the owner's PC | Thin proxy: reads `CRM_MCP_URL` + a per-business API key from env, forwards to the HTTP endpoint. No direct DB access from stdio — one code path, one auth/audit path. |

Both transports call the same tool implementations in-process (HTTP) — tool
logic lives in `backend/app/mcp/` (planned), each tool delegating to existing
service functions, not re-implementing business rules.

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
+ currency; dates ISO-8601 with timezone; ids opaque strings.

## 3. Tool catalog

Conventions: all tools prefixed `crm_`; `R`/`W` = read/write; scope shown
without the `crm:` prefix; tier per §2.6. Every tool also accepts
`business_id` unless noted. **110 tools, all `designed`.**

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

### 3.2 Contacts / companies (15)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_search_contacts` | R | contacts.view | auto | Search/filter by tag, list, lifecycle, custom field, segment. *"Mosque contacts in Hungary tagged `lead`."* |
| `crm_get_contact` | R | contacts.view | auto | Full profile: per-business tags/lists/deals/finance summary/timeline. *"Everything about Ahmed from Al-Noor."* |
| `crm_create_contact` | W | contacts.edit | auto | Create (find-or-create by email, idempotent). *"Add Yusuf, yusuf@…, to Khutbif as a lead."* |
| `crm_update_contact` | W | contacts.edit | auto | Update fields/lifecycle/owner/custom fields. *"Mark Sara as customer, owner = me."* |
| `crm_delete_contact` | W | contacts.delete | confirm | Soft-delete with preview of linked deals/subscriptions. *"Delete this duplicate contact."* |
| `crm_bulk_upsert_contacts` | W | contacts.edit | confirm | Bulk upsert ≤500 rows, per-row results, conflict policy. *"Import these 200 mosque contacts."* |
| `crm_manage_tags` | W | contacts.edit | auto | Create/rename/attach/detach tags (inline-create semantics). *"Tag these 12 contacts `ramadan-2027`."* |
| `crm_manage_lists` | W | contacts.edit | auto | Create lists, add/remove members. *"Put demo attendees in a list."* |
| `crm_list_segments` | R | contacts.view | auto | Saved segments + live member counts. *"What segments do we have?"* |
| `crm_preview_audience` | R | contacts.view | auto | Audience count + dedupe/suppression/unsubscribed breakdown, no send. *"How many would this campaign actually reach?"* |
| `crm_search_companies` | R | contacts.view | auto | Companies by name/domain, with contact/deal counts. *"Companies with open deals."* |
| `crm_upsert_company` | W | contacts.edit | auto | Create/update company (domain dedupe). *"Add Al-Noor Mosque as a company."* |
| `crm_contact_timeline` | R | contacts.view | auto | Timeline events (email, deals, payments, notes). *"Last 20 things that happened with this contact."* |
| `crm_add_contact_note` | W | contacts.edit | auto | Internal note on contact/company. *"Note: prefers calls after Maghrib."* |
| `crm_merge_contacts` | W | contacts.delete | confirm | Merge duplicates; preview what moves, loser soft-deleted. *"These two Ahmeds are the same person."* |

### 3.3 Deals / pipelines / products (13)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_list_pipelines` | R | deals.view | auto | Pipelines + stages (order, won/lost flags, colors). *"What stages does Sellwithmi have?"* |
| `crm_search_deals` | R | deals.view | auto | Filter by stage/owner/value/close date/company. *"Open deals over €500 closing this month."* |
| `crm_get_deal` | R | deals.view | auto | Deal + line items, stage history, next action. *"Details on the Al-Noor deal."* |
| `crm_create_deal` | W | deals.edit | auto | Create with contact/company/products/prices snapshot. *"New deal: Al-Noor, Majlis plan €40/mo."* |
| `crm_update_deal` | W | deals.edit | auto | Title/value/probability/close date/owner/next action. *"Push close date to Feb 1, probability 70%."* |
| `crm_move_deal_stage` | W | deals.edit | auto | Move stage; writes immutable stage history. *"Move Al-Noor to Demo Booked."* |
| `crm_mark_deal_won` | W | deals.edit | confirm | Won flow: preview project/subscription/invoice creation. *"We won Al-Noor — set everything up."* |
| `crm_mark_deal_lost` | W | deals.edit | confirm | Lost/disqualified with required exit reason (+competitor). *"Lost to competitor X, price."* |
| `crm_manage_pipeline_stages` | W | pipelines.manage | confirm | Add/rename/reorder/delete stages (delete needs move-target). *"Add a `Pilot` stage before Won."* |
| `crm_list_products` | R | products.view | auto | Products/plans with prices, intervals, trial/setup fees. *"What plans can I quote?"* |
| `crm_upsert_product` | W | products.manage | confirm | Create/update product/plan price (existing snapshots untouched). *"Raise ILM to €35 for new deals."* |
| `crm_deal_line_items` | W | deals.edit | auto | Add/remove/reprice line items on an open deal. *"Add setup fee €100 to this deal."* |
| `crm_exit_reasons` | R/W | deals.view / pipelines.manage | auto/confirm | List exit reasons; manage them with confirm. *"Add exit reason `no-budget-2027`."* |

### 3.4 Email campaigns / sequences / templates (13)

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

### 3.5 Inbox (9)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_search_conversations` | R | inbox.view | auto | Filter unread/needs-reply/classification/assigned/mine, per business or `all`. *"Interested replies I haven't answered."* |
| `crm_get_conversation` | R | inbox.view | auto | Thread (sanitized), contact/deal context; body marked untrusted (§5). *"Show me Yusuf's thread."* |
| `crm_summarize_conversation` | R | ai.use + inbox.view | auto | AI summary + structured need/budget/timeline/next step. *"Summarize this thread."* |
| `crm_draft_reply` | W | inbox.send | auto | AI/template draft only — never sends. *"Draft a reply offering a demo Thursday."* |
| `crm_send_reply` | W | inbox.send | confirm | Send reply/forward/compose; preview exact text + identity; suppression rechecked. *"Send that draft."* |
| `crm_triage_conversation` | W | inbox.edit | auto | Assign/snooze/archive/star/labels/read-unread/internal note. *"Assign to me, snooze till Monday."* |
| `crm_classify_conversation` | W | inbox.edit | auto | Set/override classification (interested/question/not-interested/…). *"This is actually interested."* |
| `crm_conversation_to_deal` | W | inbox.edit + deals.edit | confirm | Create/link deal from thread (duplicate-open-deal check). *"Turn this into a deal in Khutbif pipeline."* |
| `crm_suppress_contact` | W | inbox.edit | confirm | Suppress/unsubscribe a contact for the business. *"They asked to be removed — suppress them."* |

### 3.6 Automations (13)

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
| `crm_clone_automation_template` | W | automations.edit | auto | Clone from template gallery into a draft. *"Start from the trial-ending template."* |

### 3.7 Finance (11)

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
| `crm_finance_categories` | R/W | finance.view / finance.edit | auto/confirm | List categories; create/rename with confirm. *"Add category `3D-printing`."* |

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

### 3.9 Settings / admin (9)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_list_businesses` | R | business.view | auto | Businesses the credential can access + my role in each. *"Which businesses can you see?"* |
| `crm_business_settings` | R/W | settings.edit | auto/admin-only | Read settings; write is admin-only + confirm. *"Set default timezone to Europe/Budapest."* |
| `crm_list_users` | R | users.view | auto | Team members + per-business roles. *"Who has finance access?"* |
| `crm_manage_user_role` | W | users.manage | admin-only | Invite user, change role, remove membership. *"Make Sara sales in Sellwithmi only."* |
| `crm_email_connections_status` | R | email.accounts.manage | auto | System/campaign/inbox identities: purpose, assignments, health, DNS status — **never credentials**. *"Is campaign sending set up for Khutbif?"* |
| `crm_llm_settings` | R/W | ai.view / ai.manage | auto/admin-only | Per-task models, budget cap, usage/cost; write admin-only. *"What model runs classification? Raise budget to $20."* |
| `crm_api_keys_status` | R | api_keys.manage | auto | Key metadata: prefix, scopes, expiry, last used — never the secret. *"Which API keys are active?"* |
| `crm_manage_api_key` | W | api_keys.manage | admin-only | Revoke/rotate (new secret shown in UI only, never via MCP). *"Revoke the old sync key."* |
| `crm_webhooks_status` | R | api_keys.manage | auto | Webhooks + delivery log summary, failures. *"Are webhooks delivering?"* |

### 3.10 System (5)

| Tool | R/W | Scope | Tier | Description + example prompt |
|---|---|---|---|---|
| `crm_health` | R | business.view | auto | App/DB/worker/email/AI configured status (no secrets, no versions beyond need). *"Is everything up?"* |
| `crm_jobs_status` | R | audit.view | auto | Worker queues: pending email/automation/sync jobs, failures. *"Why hasn't that campaign sent?"* |
| `crm_audit_log` | R | audit.view | auto | Who-did-what, filterable (incl. MCP calls themselves). *"Who changed this deal yesterday?"* |
| `crm_admin_logs` | R | audit.view | auto | System diagnostics: level/source/business/search, deduped fingerprints. *"Any email errors today?"* |
| `crm_clear_admin_logs` | W | audit.view | admin-only | Delete logs (filtered/all) with count preview. *"Clear warnings older than 90 days."* |

## 4. Resources

Read-only, scope-filtered like tools; `business_id` in the URI.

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

Server-provided prompt templates; each expands to tool calls the client runs
under the caller's scopes/tiers — prompts grant nothing by themselves.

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
6. **Secrets never returned**: API keys, webhook secrets, SMTP/IMAP/SES
   credentials, OpenRouter key, tokens — status/metadata only, write-only in
   UI. Creating/rotating a secret via MCP returns "finish in Settings", not
   the secret.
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
    raised but never lowered below their §3 floor. No MCP tool can change
    MCP settings, toggles, or tiers — that control plane is UI/API only.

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
  MCP tools themselves can never change these settings (no tool in §3
  toggles another tool — control plane stays in the UI/API only).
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
| **Per-tool** | One toggle per tool (all 110), shown under its group with name, read/write, scope, current tier, last used, 30-day calls. | On, except admin/system tools (below). |
| **Per-business override** | For a chosen business, override any group/tool toggle (on/off) or clear the override to inherit global. Overrides only ever *narrow or widen within* the global setting for that business; master off still wins over everything. | No override (inherit global). |

Resolution order for a call against business B, tool T in group G:
master off → disabled. Else per-business override for (B,T), else (B,G),
else global per-tool T, else global per-group G. For `"all"`-business
calls the tool must be enabled for **at least one** business in the
credential's set, and results include only businesses where it is enabled
(never leak a disabled business's data through an aggregate). API-key
credentials resolve against their one bound business.

**Admin/system tools default OFF.** Every tool in §3.9 (Settings/admin)
and §3.10 (System) — `crm_business_settings`, `crm_manage_user_role`,
`crm_email_connections_status`, `crm_llm_settings`, `crm_api_keys_status`,
`crm_manage_api_key`, `crm_webhooks_status`, `crm_jobs_status`,
`crm_audit_log`, `crm_admin_logs`, `crm_clear_admin_logs`, … — ships
disabled at both group and tool level. An admin must explicitly enable
each one in Settings → MCP before any client can see or call it, on top of
its scope + `admin-only` tier where §3 says so. Enabling one is audited.
(`crm_list_businesses`/`crm_health` are the P0 proof tools; they too start
off with the master switch and are enabled by the admin like everything
else.)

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

Usage rows are the audit rows (§7.6) aggregated — one record per call,
written whether the call succeeded, failed, was rejected as disabled, or
was rate-limited. Retention follows the admin-logs retention setting
(default 90 days) for the call log detail; daily aggregates may be kept
longer. No usage data is exposed through MCP tools themselves except
`crm_audit_log` (P6, default off, `audit.view`).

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
| **P0** Foundation | Streamable HTTP endpoint, per-business+user API-key auth (OAuth-ready), tool registry, Settings → MCP admin tab (master/group/tool/business toggles, tier setting, usage dashboard), audit, rate limits, disabled = unlisted + rejected (§7) | `crm_health`, `crm_list_businesses` (proof tools) | designed |
| **P1** Read-only reporting | Dashboard/funnel/revenue/forecast/campaign stats/finance queries + read/search tools across domains; zero write tools exposed | §3.1 all (11) + read tools from §3.2–§3.8 (32) = 43 | designed |
| **P2** Contacts/deals | Contacts/companies/deals/pipelines CRUD, bulk dry-run + confirm, tags/lists/segments | §3.2 writes (9) + §3.3 writes excl. products (7) = 16 | designed |
| **P3** Email/inbox | Campaigns/sequences draft/audience/pace/schedule/pause/stats, inbox triage/draft/send (send = confirm tier) | §3.4 writes (9) + §3.5 writes (7) = 16 | designed |
| **P4** Automations | Create/edit funnel, conditions, validate, dry-run/simulate, publish/pause, enroll, stats | §3.6 writes (8) | designed |
| **P5** Finance/projects | Finance writes, projects/tasks/calendar/booking, products | §3.7 writes (6) + §3.8 writes (6) + `crm_upsert_product` = 13 | designed |
| **P6** Admin/system | Businesses/users/roles/email health/LLM config/logs/API keys — admin-only, **default OFF** (§7.2) | §3.9 + §3.10 remainder (12) | designed |
| **P7** Resources/prompts + hardening | Resources (§4), prompts (§5), client setup docs (Claude/Codex/ChatGPT), load/hardening tests | — (resources/prompts) | designed |

Tool count check: 2 + 43 + 16 + 16 + 8 + 13 + 12 = **110**, the full §3
catalog (`crm_exit_reasons` and `crm_finance_categories` ship read in P1,
write side in P2/P5 respectively — counted once, in P1).

## 9. Open questions


1. OAuth provider: build on CRM auth (consent UI work) vs API-keys-only v1?
   Which hosted client is the first target?
2. Should `crm_create_automation_from_description` use the CRM's OpenRouter
   per-task model (server-side generation) or return a structured brief for
   the calling model to fill? (Cost, quality, injection surface differ.)
3. Confirmation UX in clients that don't render previews well — is a
   text-only preview + token acceptable, or do we need an approval link back
   into the CRM UI (push notification)?
4. Per-tool vs per-scope rate limits for bulk/reporting under real usage?
5. Should stdio proxy support multiple businesses (one key each) in one
   client config, or stay one-business-per-server-instance?
6. Data-residency/PII: any fields (notes, email bodies) that should be
   excluded from MCP entirely, even with scope?
7. Versioning: tool-name/schema changes — semver the server, deprecate with
   aliases for one release?
8. Webhook/event subscription over MCP (server notifications) — needed, or
   do existing outgoing webhooks cover it?
