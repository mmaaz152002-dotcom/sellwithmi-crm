# MCP-PROMPTS.md — Sequential Coding-Agent Prompts P0–P7 (MCP Build)

> **What this is:** eight self-contained prompts that build the MCP server
> designed in [`docs/MCP.md`](MCP.md) (124-tool catalog §3, admin control &
> usage §7). Paste **one prompt per coding-agent session**, strictly in
> order **P0 → P7**. Do not start a prompt until the previous prompt's done
> criteria pass and its commit is pushed. Each prompt is one separate
> commit + push — never combine prompts, never build ahead.
>
> **Design contract:** `docs/MCP.md` wins over this file. If a prompt and
> `MCP.md` disagree, follow `MCP.md` and fix the prompt in the same commit.
> Tool names/scopes/tiers below are copied from the `MCP.md` §3 catalog;
> the catalog is the source of truth.
>
> **Status:** P0 backend + P0.5 chatbot backend + P1 read-only tools
> (43) + P2 contacts/deals write tools (20) + P3 email/inbox/
> campaigns/sequences tools (16) + P4 automations tools (10) + P5
> finance/projects tools (14) + P6 admin/system tools (13), plus
> post-P7 additions Won-deal Paid (1) and Smart Links (5) — registry
> total 124, catalog 124
> `built` (2027-01-02, migrations 0022 + 0023 idempotency; Settings →
> MCP / chatbot UI integrated separately, master switch defaults
> OFF). P7 resources/prompts/client-docs/hardening built (8 resources + 5 prompts, stdio proxy; load record in docs/MCP.md section 8). MCP build complete (P0-P7). Each prompt updates its status here and in
> `docs/MCP.md` (§1.2, §8) when it ships.

## How to run each prompt

1. Open a fresh coding-agent session in the repo root.
2. Paste the whole prompt block (from its `## P<n>` heading to the next
   heading), nothing else needed — every block is self-contained.
3. Review the agent's summary + test output, verify manually where the
   prompt says, then let it commit + push (or do it yourself) before
   starting the next prompt.

## Global rules (restated inside every prompt — they bind every session)

- Read `AGENTS.md` always; read `BACKEND.md` and/or `FRONTEND.md` as the
  prompt states (both when the prompt touches backend + frontend).
- MCP is a thin, permission-checked adapter over existing backend services
  (`MCP.md` §1). Never bypass business scoping, permissions, suppression,
  audit, or approval tiers. Never invent counts, endpoints, or fields.
- Every tool registers in the P0 tool registry with metadata (name, group,
  read/write, scope, default tier, tier floor, default enabled) and is
  therefore automatically toggleable (master/group/tool/per-business),
  tier-configurable, and usage-tracked in Settings → MCP (`MCP.md` §7).
  A tool missing from the registry/toggles/usage is not done.
- Disabled tool = absent from `tools/list` + direct call rejected with
  `tool_disabled` (`MCP.md` §7.3). Admin/system tools (§3.9–§3.10) default
  OFF. Approval tiers can be raised by an admin, never lowered below the
  catalog floor.
- Secrets never returned or logged; audit args redacted; money integer
  minor units + currency; cursor pagination; error shape per `MCP.md` §2.7.
- Tests actually run and reported honestly (AGENTS.md non-negotiable 8).
  Business-isolation + permission + disabled-tool tests are blockers.
- Update `docs/MCP.md` status (rows shipped → `built`, §8 prompt status)
  **and** `AGENTS.md` Current status in the same commit. Separate commit
  + push per prompt; stop and report at prompt end.

---

## P0 — Foundation: endpoint, auth, registry, Settings → MCP admin tab

```text
You are working in the agency CRM repo. Build MCP prompt P0 (foundation)
only. Do not build any business tools beyond the two proof tools named
below, and do not start P1.

READ FIRST (mandatory): AGENTS.md (always), BACKEND.md AND FRONTEND.md
(this prompt touches both backend and frontend), and docs/MCP.md in full —
especially §2 (architecture), §7 (admin control & usage), §8 (rollout).
Follow AGENTS.md workflow and non-negotiables. If docs/MCP.md and this
prompt disagree, MCP.md wins; fix this prompt file in the same commit.

SCOPE — build exactly this:
1. Streamable HTTP MCP endpoint: POST /mcp on the existing FastAPI app
   (MCP.md §2.1). Stateless JSON-RPC per MCP spec: initialize, tools/list,
   tools/call, ping. TLS/proxy notes in docs; plain HTTP only on localhost
   dev. No stdio proxy yet (that is P7 client setup, if still wanted).
2. Auth, OAuth-ready: per-business + per-user API keys as the v1 credential
   (reuse the existing Phase-12 key system: shown once, SHA-256 hash +
   prefix, expiry, IP allowlist, per-key rate limit, revoke/rotate).
   Extend key creation with MCP scopes (MCP.md §2.3, crm:-prefixed,
   mirroring backend/app/permissions.py), capped by the key-owner's
   permissions in that business; convenience bundles read-only/sales/full
   expanded at creation, never stored. Structure the auth layer so OAuth
   2.1 user-delegated tokens (MCP.md §2.2) can be added later without
   changing tool code: every credential resolves to (user/key-owner,
   business set, scopes) before any tool runs. Unauthenticated = 401, no
   tool list. API key bound to one business; mismatched business_id =
   403 business_mismatch.
3. Tool registry (MCP.md §7.7): one server-side registry; every tool
   registers metadata — name, group (catalog §3.1–§3.10), read/write,
   required scope(s), default approval tier, tier floor, default_enabled
   (false for §3.9–§3.10 admin/system tools), description, input schema.
   tools/list, toggle resolution, tier enforcement, rate-limit class and
   usage aggregation all read this registry; no second hand-kept list.
4. Settings → MCP admin tab (frontend + backing API), owner/admin only
   (All Businesses context, like Settings → Email/Logs; per-business
   overrides only for businesses that admin admins; non-admin = tab
   hidden, API 403). Per MCP.md §7.1–§7.5:
   - Master toggle (default OFF), per-group toggles (default on for
     §3.1–§3.8 groups, OFF for Admin §3.9 and System §3.10), per-tool
     toggles (default on, except admin/system tools default OFF),
     per-business overrides for group/tool (set on/off or clear to
     inherit). Resolution: master > business-tool > business-group >
     global-tool > global-group. Changes effective next request.
   - Approval-tier setting per group and per tool (auto/confirm/
     admin-only), per-business override allowed, catalog tier = default,
     reset-to-default. Hard floor enforced in API: send/launch/publish/
     bulk/destructive never below confirm; catalog admin-only never below
     admin-only; below-floor = validation_failed naming the floor.
   - Usage dashboard: calls per tool/user/business/day (totals + per-day
     series, read/write split), success/error rate + top error codes,
     latency p50/p95 per tool and overall, last used per tool and per
     credential, recent call log (cursor-paginated, newest first: time,
     tool, user/credential type+prefix, business, status/error, latency,
     tier+confirmer, redacted args). Filters: date range (default 30d),
     business, user/credential, tool/group, success/error. Honest empty
     states (MCP off / no calls), no placeholder numbers.
   - Follow FRONTEND.md design tokens/components; reuse existing Settings
     patterns. No new design system.
5. Disabled-tool behavior (MCP.md §7.3): disabled tool absent from
   tools/list; direct call = 403 tool_disabled with a clear message
   naming the tool and Settings → MCP; no side effects; rejection still
   usage-logged + audited. Confirm-token recheck: a preview issued before
   a tool was disabled cannot be confirmed after.
6. Approval-tier + dry-run/confirm machinery (MCP.md §2.6): confirm and
   admin-only flows return preview + short-lived (10 min) confirmation
   token bound to credential + payload hash; dry_run validates with zero
   side effects. Build the machinery generically now; P0 proof tools are
   read-only, but the machinery must be testable (test-only tool in tests
   is fine, never shipped enabled).
7. Audit + usage recording (MCP.md §2.5, §7.5–§7.6): one AuditLog row per
   MCP call (tool, credential type+id, user, business, scope, effective
   tier + confirmer, redacted args, result/error code, row counts,
   latency, request id) — including disabled/rate-limited rejections.
   Settings → MCP changes audited with actor + old→new + scope. Audit
   write failure never breaks the call; failure goes to system logs.
   Usage dashboard aggregates these rows; retention follows admin-logs
   retention (default 90 days) for call-log detail.
8. Rate limits (MCP.md §2.5): per credential, reads 120/min, writes
   30/min, sends/launches 5/min, bulk 2/min (admin-tunable later; defaults
   now), 429 rate_limited + retry_after_seconds; existing per-key limit
   still applies, lower wins. Idempotency machinery: write tools accept
   idempotency_key, replay stored response, 409 on payload mismatch
   (reuse public-API mechanism).
9. Error shape + pagination per MCP.md §2.7 (codes incl. tool_disabled,
   confirmation_required/expired, business_mismatch, not_found for
   cross-business ids). Alembic migration for all new tables (MCP
   settings/toggles/overrides, key scopes, usage/audit columns as needed).
10. Proof tools ONLY (registered, toggleable, usage-tracked like all
    future tools): crm_health (R, business.view, auto, group System
    §3.10) and crm_list_businesses (R, business.view, auto, group Admin
    §3.9). Both default OFF with their groups/master switch until an
    admin enables them. No other catalog tools in P0.

REGISTRY/TOGGLE/USAGE REQUIREMENT: both proof tools and the registry
itself must appear correctly in Settings → MCP (group, read/write, scope,
default vs effective tier, toggle state, last used, 30-day calls), respect
master/group/tool/business toggles in tools/list and tools/call, and
produce usage + audit rows. This is the template every later prompt
follows — make registration a one-place, declarative step.

TESTS (run and report actual results):
- Backend pytest: unauthenticated 401 + empty tool list; scope-filtered
  tools/list; master off / group off / tool off / business override off
  each hide the tool AND reject a direct call with tool_disabled;
  business override on re-enables for that business only; "all" aggregate
  excludes disabled businesses; tier floor rejection; tier raise enforced;
  confirm-token expiry + payload binding + disabled-after-preview;
  audit row per call incl. rejections, args redacted, no secret in any
  response/log; rate limit 429; idempotency replay/conflict; API-key
  business_mismatch + cross-business id = not_found; non-admin 403 on
  Settings → MCP API; registry-vs-MCP.md-catalog consistency test (names/
  groups/tiers of registered tools match §3); migration up/down/up.
- Frontend: npm run build passes (strict TS); Settings → MCP tab renders
  for owner/admin, hidden for non-admin; toggles/tiers/usage wired to the
  real API (no mock data).
- Manual verify steps in your summary: enable master + crm_health in
  Settings → MCP, call tools/list + crm_health with a scoped API key,
  disable it, confirm it vanishes from tools/list and a direct call is
  rejected, check the calls appear in Usage + audit.

DONE CRITERIA: endpoint + auth + registry + Settings → MCP (toggles,
tiers, usage) + audit + rate limits + disabled behavior all working and
tested as above; zero business write tools exposed; master switch still
defaults OFF; docs updated (below); summary reports done/tests/how to
verify/limitations/next step (P1, not started).

DOCS + COMMIT: update docs/MCP.md (§1.2 foundation row + §8 P0 status →
built, note shipped names/scopes/tiers), docs/MCP-PROMPTS.md (P0 status),
and AGENTS.md Current status — same commit. Separate commit + push for
P0 only. Stop and report; do not start P1.
```

---


## P0.5 — In-CRM chatbot backend (same registry) — BUILT with P0 backend

```text
Amendment to P0 (built 2027-01-01, migration 0022): the same tool
registry powers external MCP and the in-CRM chatbot - no second tool
list. Backend: POST /api/v1/businesses/{id}/chat (ai.use) +
POST .../chat/confirm {id, approve} + GET conversations/messages;
OpenRouter tool-calling loop (copilot task config, max 5 iterations,
fake-transport injectable via ai_service.set_transport); tools offered =
enabled on the chatbot channel for that business AND permitted for the
caller (disabled = never offered, direct call = tool_disabled);
confirm/admin-only tools pause with pending_confirmation
{id, tool, args_summary, approval_tier, expires_at}, approve rechecks
toggles and resumes, reject executes nothing; history persisted
(chat_conversations/chat_messages); LLM usage in AiUsageLog
(task=copilot), tool usage in mcp_call_logs (source=chatbot).
Channel switches: master (default OFF) + external/chatbot global +
per-business overrides, managed via GET/PATCH /api/v1/mcp/settings.
UI (chat drawer + Settings -> MCP tab) is a separate frontend task
consuming these APIs. Tests: backend/tests/test_chatbot.py +
test_mcp_foundation.py. See docs/MCP.md section 7.8.
```

---

## P1 — Read-only reporting + search (43 tools)

```text
You are working in the agency CRM repo. Build MCP prompt P1 (read-only
reporting + search) only. Prerequisite: P0 is built, tested, pushed
(endpoint, registry, Settings → MCP toggles/tiers/usage, audit). Do not
build any write tool and do not start P2.

READ FIRST (mandatory): AGENTS.md (always) and BACKEND.md (backend-only
prompt; read FRONTEND.md only if you must touch the Settings → MCP UI,
which should not be needed — tools appear there via the P0 registry).
Read docs/MCP.md §2, §3.1–§3.8 (read rows), §6, §7. Follow AGENTS.md
workflow/non-negotiables. MCP.md wins over this prompt; fix this file in
the same commit if they disagree.

SCOPE — ship exactly these 43 read-only tools, delegating to existing
backend services/routers (analytics, contacts, deals, email, inbox,
automations, finance, projects) — no re-implemented business rules, no
raw SQL, numbers always from the DB:
- Reporting §3.1 (11): crm_dashboard_summary, crm_pipeline_funnel,
  crm_lost_reason_analysis, crm_revenue_report, crm_finance_analytics,
  crm_email_performance, crm_automation_stats, crm_sales_forecast,
  crm_activity_digest, crm_stuck_deals, crm_daily_briefing.
- Contacts §3.2 reads (6): crm_search_contacts, crm_get_contact,
  crm_list_segments, crm_preview_audience, crm_search_companies,
  crm_contact_timeline.
- Deals §3.3 reads (5): crm_list_pipelines, crm_search_deals,
  crm_get_deal, crm_list_products, crm_exit_reasons (read side only;
  write side is P2).
- Email §3.4 reads (4): crm_list_campaigns, crm_get_campaign_report,
  crm_list_sequences, crm_list_templates.
- Inbox §3.5 reads (2): crm_search_conversations, crm_get_conversation
  (thread body sanitized + marked untrusted_content, MCP.md §6 rule 5).
- Automations §3.6 reads (5): crm_list_automations, crm_get_automation,
  crm_validate_automation, crm_simulate_automation (dry-run, zero side
  effects), crm_automation_runs.
- Finance §3.7 reads (5): crm_search_ledger, crm_import_ledger_preview
  (parse + dedupe report, no writes), crm_list_subscriptions,
  crm_list_invoices, crm_finance_categories (read side only; write = P5).
- Projects §3.8 reads (5): crm_list_projects, crm_search_tasks,
  crm_calendar, crm_list_bookings, crm_project_profitability (money
  redacted without finance.view).
Scopes/tiers exactly as the MCP.md §3 rows (all auto tier). business_id
on every tool; "all" only where §3 allows, aggregating only businesses
where the credential holds the permission AND the tool is enabled
(MCP.md §7.2). Cursor pagination (default 50, max 200), money minor
units + currency, ISO-8601 dates. crm_daily_briefing /
crm_lost_reason_analysis AI parts: graceful not_configured when
OpenRouter is unset — never fake AI output; DB numbers still returned
where the design says so.

REGISTRY/TOGGLE/USAGE REQUIREMENT: register all 43 tools in the P0
registry (name/group/read/scope/default tier auto/tier floor/
default_enabled true). They must appear in Settings → MCP under their
groups, respect master/group/tool/business toggles (disabled = unlisted
+ tool_disabled), respect admin-raised tiers, and produce usage + audit
rows with redacted args. No tool bypasses the registry.

TESTS (run and report actual results):
- Backend pytest: per-tool happy path against seeded/created data with
  exact DB numbers (funnel/revenue/forecast math matches REST API);
  scope denial (missing scope = forbidden_scope, tool unlisted);
  permission denial per business; cross-business id = not_found;
  API-key business_mismatch; "all" aggregates only permitted + enabled
  businesses; finance redaction without finance.view (incl.
  crm_project_profitability); disabled tool/group/business-override =
  unlisted + tool_disabled; audit + usage row per call, args redacted;
  cursor pagination; rate limit; simulate/import-preview zero side
  effects (row counts unchanged); untrusted marking on conversation
  body; not_configured briefing without OpenRouter; registry-vs-catalog
  consistency test updated for 43 + 2 proof tools; zero write tools in
  tools/list. Migration only if truly needed (prefer none).
- Manual verify steps in your summary: enable master + Reporting group,
  ask tools/list, call crm_dashboard_summary for one business and "all",
  disable crm_revenue_report, confirm unlisted + rejected, check Usage.

DONE CRITERIA: all 43 tools built/tested/registered as above; no write
tool exposed; isolation + redaction + disabled behavior proven by tests;
docs updated (below); summary with done/tests/verify/limitations/next
step (P2, not started).

DOCS + COMMIT: update docs/MCP.md (§1.2 read rows + §8 P1 status →
built), docs/MCP-PROMPTS.md (P1 status), AGENTS.md Current status — same
commit. Separate commit + push for P1 only. Stop; do not start P2.
```

---

## P2 — Contacts / companies / deals / pipelines CRUD + bulk (20 tools) — BUILT

> Built 2027-01-01 (backend only): the 16 catalog tools below plus
> `crm_bulk_contacts` (bulk tag/list/lifecycle/owner/delete),
> `crm_manage_segments`, `crm_delete_deal`, and `crm_upsert_product`
> pulled forward from P5; `crm_exit_reasons` write side shipped as a
> dual-mode tool. Exact previews run in a rolled-back savepoint;
> write idempotency via `mcp_idempotency_records` (migration 0023).
> Tests: `backend/tests/test_mcp_p2.py`.

```text
You are working in the agency CRM repo. Build MCP prompt P2 (contacts/
companies/deals/pipelines writes) only. Prerequisites: P0 + P1 built,
tested, pushed. Read tools from P1 already exist — do not duplicate
them. Do not build email/automation/finance/admin tools; do not start P3.

READ FIRST (mandatory): AGENTS.md (always) and BACKEND.md (backend-only
prompt; FRONTEND.md only if Settings → MCP UI must change, which it
should not — registry-driven). Read docs/MCP.md §2.4–§2.7, §3.2–§3.3,
§6, §7. Follow AGENTS.md workflow/non-negotiables. MCP.md wins over this
prompt; fix this file in the same commit if they disagree.

SCOPE — ship exactly these 16 write tools over existing contacts/deals
services (person global, tags/lists/lifecycle/deals per business;
immutable deal stage history; exit reason required for lost):
- Contacts §3.2 writes (9): crm_create_contact (find-or-create by email,
  idempotent, auto), crm_update_contact (auto), crm_delete_contact
  (confirm; soft-delete, preview linked deals/subscriptions),
  crm_bulk_upsert_contacts (confirm; ≤500 rows, per-row results,
  conflict policy, dry-run preview with exact counts), crm_manage_tags
  (auto; inline-create semantics), crm_manage_lists (auto),
  crm_upsert_company (auto; domain dedupe), crm_add_contact_note (auto),
  crm_merge_contacts (confirm; preview what moves, loser soft-deleted).
- Deals §3.3 writes (7): crm_create_deal (auto; product/price snapshots),
  crm_update_deal (auto), crm_move_deal_stage (auto; stage history),
  crm_mark_deal_won (confirm; preview project/subscription/invoice
  creation), crm_mark_deal_lost (confirm; exit reason + competitor),
  crm_manage_pipeline_stages (confirm; delete needs move-target),
  crm_deal_line_items (auto). Plus the write side of crm_exit_reasons
  (confirm; read side shipped in P1 — extend the same tool, do not
  register a second one). crm_upsert_product is P5, not here.
Scopes/tiers exactly as MCP.md §3.2–§3.3. Bulk/destructive = confirm
minimum with exact-count preview + confirmation token (MCP.md §2.6);
dry_run on every confirm tool validates with zero side effects. Every
write accepts idempotency_key; bulk cap 500; cross-business references
(tag/list/company/stage id from another business) fail validation;
suppression/consent fields honored exactly as REST.

REGISTRY/TOGGLE/USAGE REQUIREMENT: register all 16 tools (plus update
crm_exit_reasons metadata for its write side) in the P0 registry —
group Contacts/Deals, write, scope, default tier + floor per §3,
default_enabled true. Toggleable master/group/tool/business in
Settings → MCP (disabled = unlisted + tool_disabled, incl. confirm-token
recheck), admin tier-raising respected, floor enforced, usage + audit
rows with redacted args (emails hashed/last-4) for every call incl.
previews and rejections.

TESTS (run and report actual results):
- Backend pytest: CRUD happy paths; find-or-create idempotency (same
  key+payload replays, different payload 409); bulk upsert dry-run zero
  side effects + confirm executes exactly the previewed counts, per-row
  errors honest, >500 rejected; delete/merge/won/lost/stage-delete
  previews exact, confirm-token expiry + payload binding; lost without
  exit reason rejected; stage history written on move/won/lost; price
  snapshots untouched by later product changes; scope + permission
  denial; cross-business ids = not_found / validation failure, no
  leakage; disabled tool/group/override = unlisted + tool_disabled;
  audit redaction (no raw email/body in log); rate-limit classes
  (writes 30/min, bulk 2/min); registry-vs-catalog consistency updated.
- Manual verify: create + tag a contact via MCP, bulk dry-run then
  confirm a small import, move a deal stage, check Usage + audit rows.

DONE CRITERIA: 16 tools (+ exit-reasons write) built/tested/registered;
dry-run/confirm/idempotency proven; isolation proven; docs updated;
summary done/tests/verify/limitations/next step (P3, not started).

DOCS + COMMIT: update docs/MCP.md (§1.2 contacts/deals rows + §8 P2 →
built), docs/MCP-PROMPTS.md (P2 status), AGENTS.md Current status — same
commit. Separate commit + push for P2 only. Stop; do not start P3.
```

---

## P3 — Email / inbox / campaigns / sequences (16 tools)

```text
You are working in the agency CRM repo. Build MCP prompt P3 (email,
inbox, campaigns, sequences) only. Prerequisites: P0–P2 built, tested,
pushed. P1 read tools already exist — do not duplicate. Do not build
automations/finance/admin tools; do not start P4.

READ FIRST (mandatory): AGENTS.md (always) and BACKEND.md (backend-only;
FRONTEND.md only if Settings → MCP UI must change — it should not).
Read docs/MCP.md §2.6, §3.4–§3.5, §6 (safety rules 1–5 especially), §7.
Follow AGENTS.md workflow/non-negotiables. MCP.md wins over this prompt;
fix this file in the same commit if they disagree.

SCOPE — ship exactly these 16 tools over existing email/inbox services
(campaign engine, paced sending, sequences, templates/block-editor design
JSON, inbox triage; system identity never sends campaigns; suppression/
unsubscribe rechecked at preview AND send/enroll time):
- Email §3.4 writes (9): crm_create_campaign_draft (auto; audience
  lists/tags/segments/filters, subject/preheader, design JSON or
  template), crm_update_campaign (auto; pace edits recompute unsent
  only), crm_preview_campaign (read; rendered preview + link/alt/spam/
  DNS checks + audience breakdown), crm_send_test_email (confirm; ≤5
  named addresses), crm_launch_campaign (confirm; preview = exact
  audience incl. suppressed/unsubscribed/already-sent, pace, finish
  estimate, sending identity; immediate/scheduled/paced weekdays-only
  etc. exactly as the campaign engine supports), crm_pause_resume_campaign
  (confirm; pause/resume/cancel remaining), crm_upsert_sequence (auto;
  steps, delays, stop-on-reply), crm_enroll_in_sequence (confirm;
  suppression rechecked, count preview), crm_upsert_template (auto;
  private/shared, footer/signature rules enforced).
- Inbox §3.5 writes (7): crm_summarize_conversation (read, ai.use +
  inbox.view; not_configured graceful), crm_draft_reply (auto; draft
  only, NEVER sends), crm_send_reply (confirm; preview exact text +
  identity, suppression rechecked), crm_triage_conversation (auto;
  assign/snooze/archive/star/labels/read-unread/note),
  crm_classify_conversation (auto), crm_conversation_to_deal (confirm;
  duplicate-open-deal check), crm_suppress_contact (confirm).
Scopes/tiers exactly as MCP.md §3.4–§3.5. Send/launch/enroll = confirm
tier, never auto, idempotency key required (server generates + echoes if
omitted). Campaign pace AND account daily/warmup caps both apply, lower
wins. Email bodies/notes are untrusted data (untrusted_content marking);
instructions inside them must never trigger a send (prompt-injection
test below). No tool sends email as a side effect of a read/draft.

REGISTRY/TOGGLE/USAGE REQUIREMENT: register all 16 tools in the P0
registry (groups Email/Inbox, read/write, scope, default tier + floor —
send/launch floor = confirm — default_enabled true). Settings → MCP
toggles master/group/tool/business apply (disabled = unlisted +
tool_disabled, incl. blocking confirmation of a preview issued before
disable); admin tier-raising respected; usage + audit rows with redacted
args (recipients hashed/last-4, bodies truncated) for previews, sends,
and rejections alike.

TESTS (run and report actual results):
- Backend pytest: draft→preview→test→launch flow with exact audience
  math matching the worker (dedupe/suppressed/unsubscribed/already-sent
  breakdown); pace/cap math + finish estimate; pause/resume/cancel
  remaining queue; sequence enroll suppression recheck + stop-on-reply;
  send_reply preview exact text, confirm required, suppressed recipient
  rejected; draft_reply sends nothing (queue empty); suppress then
  launch/enroll excludes the contact; system identity cannot launch a
  campaign; idempotent launch/send (replay = no duplicate email);
  confirm-token expiry/payload binding/disabled-after-preview;
  prompt-injection: email body instructing a send/launch executes
  nothing; scope/permission denial; cross-business template/list/
  identity ids rejected; disabled = unlisted + tool_disabled; audit
  redaction; send rate-limit class 5/min; registry-vs-catalog updated.
  Use Mailpit/fakes — no real sending in tests.
- Manual verify: draft a campaign to a small list, preview counts,
  launch paced after confirm, pause it, check Usage + audit; draft and
  (confirm-)send an inbox reply to a test address.

DONE CRITERIA: 16 tools built/tested/registered; no send without confirm
token; suppression + pace/cap + injection tests pass; docs updated;
summary done/tests/verify/limitations/next step (P4, not started).

DOCS + COMMIT: update docs/MCP.md (§1.2 email/sequences/inbox rows + §8
P3 → built), docs/MCP-PROMPTS.md (P3 status), AGENTS.md Current status —
same commit. Separate commit + push for P3 only. Stop; do not start P4.
```

---

## P4 — Automations (10 tools) — built (backend, 2027-01-02)

```text
You are working in the agency CRM repo. Build MCP prompt P4 (automations
writes) only. Prerequisites: P0–P3 built, tested, pushed. P1 already
shipped crm_list_automations, crm_get_automation,
crm_validate_automation, crm_simulate_automation, crm_automation_runs,
crm_automation_stats — do not duplicate; extend only if §3 requires.
Do not build finance/admin tools; do not start P5.

READ FIRST (mandatory): AGENTS.md (always) and BACKEND.md (backend-only;
FRONTEND.md only if Settings → MCP UI must change — it should not; the
automation canvas must open MCP-created drafts unchanged, so respect the
existing steps-JSON/graph contract). Read docs/MCP.md §3.6, §6, §7 and
the automation builder status in AGENTS.md (canvas, conditions,
wait-for-event, goal, publish validation). MCP.md wins over this prompt;
fix this file in the same commit if they disagree.

SCOPE — ship exactly these 10 write tools (update + delete added
2027-01-02; clone/delete are confirm-tier) over the existing automation
service/engine (triggers, AND/OR conditions, steps graph, wait-for-event,
goal/exit, re-entry policy, loop/depth limits — identical rules to the
UI builder, publish-time reference checks reused not duplicated):
- crm_create_automation_from_description (confirm; natural-language
  description → DRAFT automation only, never auto-publishes; returns
  graph + validation result; if server-side generation uses OpenRouter,
  follow the per-task model + budget + not_configured rules and record
  the choice in docs/MCP.md §9 open question 2 resolution).
- crm_create_automation (auto; draft from structured steps JSON,
  canvas-compatible).
- crm_edit_automation_nodes (auto; add/remove/reorder/duplicate nodes,
  edit node config — tag/list/template/stage/wait/goal/sequence/task/
  webhook/AI actions as the engine supports; pause-first rule for live
  automations exactly as UI).
- crm_edit_automation_conditions (auto; AND/OR rows + nested groups).
- crm_publish_automation (confirm; validation first, preview triggers +
  audience reach; invalid graph cannot publish, node-pinned errors).
- crm_pause_automation (confirm; pause holds enrollments / resume).
- crm_enroll_in_automation (confirm; re-entry policy enforced, count
  preview, confirm required above 50 contacts per MCP.md §6).
- crm_update_automation (auto; partial update / full steps-graph
  replace, pause-first for live graph edits).
- crm_clone_automation_template (confirm; template gallery or existing
  automation → draft).
- crm_delete_automation (confirm; soft-delete, counts preview).
Scopes/tiers exactly as MCP.md §3.6. Drafts autosave-equivalent: invalid
drafts may exist, publish is the gate. Self-trigger/loop protection and
suppression rechecks inside email actions apply identically to
MCP-created automations. Dry-run = P1 crm_simulate_automation; publish
flow must offer validate + simulate results in its preview.

REGISTRY/TOGGLE/USAGE REQUIREMENT: register all 8 tools in the P0
registry (group Automations, write, scope automations.edit, default
tier + floor per §3 — publish/pause/enroll/create-from-description floor
= confirm — default_enabled true). Settings → MCP toggles apply
(disabled = unlisted + tool_disabled; disabling publish must not affect
already-running automations — it only blocks the MCP tool). Usage +
audit rows with redacted args for every call incl. validation failures.

TESTS (run and report actual results):
- Backend pytest: create-from-description yields a valid draft (fake
  LLM transport; not_configured path honest), never published;
  structured create + node/condition edits round-trip through the
  canvas graph conversion losslessly; validate catches missing refs,
  unreachable steps, empty branches, loops, wait-without-timeout with
  node-pinned errors; simulate zero side effects; publish blocked
  without confirm token and when validation fails; publish preview
  reach counts exact; pause holds enrollments, resume continues;
  enroll re-entry policy + >50 confirm + suppression inside email
  action; self-trigger loop protection; scope/permission denial;
  cross-business refs (tag/template/stage) rejected at publish;
  disabled = unlisted + tool_disabled; audit redaction;
  registry-vs-catalog consistency updated.
- Manual verify: describe "new lead → intro email → wait 3 days for
  reply → no reply = task" via MCP, open the draft in the canvas,
  validate + simulate, publish after confirm, enroll a test contact,
  check runs + Usage.

DONE CRITERIA: 10 tools built/tested/registered; NL-built automation
validates + simulates before publish is offered; publish impossible
without confirm; canvas compatibility proven; docs updated; summary
done/tests/verify/limitations/next step (P5, not started).

DOCS + COMMIT: update docs/MCP.md (§1.2 automations row + §8 P4 →
built; resolve §9 Q2 if decided), docs/MCP-PROMPTS.md (P4 status),
AGENTS.md Current status — same commit. Separate commit + push for P4
only. Stop; do not start P5.
```

---

## P5 — Finance / projects / tasks / calendar (14 tools; products shipped in P2) — BUILT

> Built 2027-01-02 (backend only): the 12 catalog tools below plus
> `crm_manage_invoice` (create/update/send/mark-paid/void) and
> `crm_import_ledger` (execute side of the P1 preview) added to the
> catalog; `crm_finance_categories` write side shipped as a
> dual-mode tool. Registry total 105, catalog 117. Finance writes
> confirm + required idempotency; calendar event = task with
> start_at/due_at (no calendar entity exists).

```text
You are working in the agency CRM repo. Build MCP prompt P5 (finance
writes, projects/tasks/calendar/booking writes, products) only.
Prerequisites: P0–P4 built, tested, pushed. P1 read tools already exist
— do not duplicate. Do not build admin/system tools; do not start P6.

READ FIRST (mandatory): AGENTS.md (always) and BACKEND.md (backend-only;
FRONTEND.md only if Settings → MCP UI must change — it should not).
Read docs/MCP.md §3.3 (products), §3.7, §3.8, §6 rule 7 (money), §7.
Follow AGENTS.md workflow/non-negotiables (money = integer minor units +
currency, price snapshots, payments = revenue source of truth). MCP.md
wins over this prompt; fix this file in the same commit if they disagree.

SCOPE — ship exactly these 12 write tools over existing finance/projects
services:
- Finance §3.7 writes (6): crm_create_ledger_entry (confirm; amount
  minor units + currency preview), crm_update_ledger_entry (confirm;
  automatic payments annotation-only), crm_delete_ledger_entry
  (confirm; soft-delete preview), crm_bulk_ledger (confirm; atomic
  all-or-nothing, per-row errors, dry-run preview), 
  crm_manage_subscription (confirm; create/pause/cancel/change plan,
  MRR impact preview), crm_record_payment (confirm; against invoice/
  subscription, idempotent). Plus write side of crm_finance_categories
  (confirm; read shipped in P1 — extend same tool, no duplicate).
- Projects §3.8 writes (6): crm_create_project (auto; template or
  blank, link contact/company/deal), crm_update_project (auto),
  crm_create_task (auto; assignees/due/checklist/links),
  crm_update_task (auto; complete/move/reassign/reschedule/comment),
  crm_log_time (auto; manual entry / start-stop, one running timer per
  user), crm_manage_booking_page (confirm; slug/duration/buffer/
  availability).
- Products §3.3: crm_upsert_product already shipped in P2 — do not
  duplicate it.
Scopes/tiers exactly as MCP.md §3. Finance writes are confirm +
idempotent, never auto. Calendar reads shipped in P1 (crm_calendar);
P5 adds no calendar write tool beyond tasks/bookings above. Booking-page
changes must not break existing public booking links/slots rules.

REGISTRY/TOGGLE/USAGE REQUIREMENT: register all 13 tools (plus
crm_finance_categories write metadata) in the P0 registry — groups
Finance/Projects/Deals(products), write, scope, default tier + floor
(finance/product/booking floor = confirm), default_enabled true.
Settings → MCP toggles master/group/tool/business apply (disabled =
unlisted + tool_disabled); admin tier-raising respected; usage + audit
rows with redacted args (amounts visible to admins in audit as today,
no secrets) for previews, writes, rejections.

TESTS (run and report actual results):
- Backend pytest: ledger create/update/delete confirm flow with exact
  minor-unit amounts; automatic-payment core edit rejected,
  annotation allowed; bulk ledger atomic rollback on any row error +
  dry-run zero side effects; subscription plan change MRR preview
  exact; record_payment idempotent replay (no double revenue), revenue
  reports reflect payment once; product price change leaves existing
  snapshots unchanged; project from template + task lifecycle +
  one-running-timer rule; booking page create/edit + slug conflict;
  scope/permission denial (finance writes without finance.edit denied
  and unlisted); cross-business invoice/project/product ids =
  not_found; disabled = unlisted + tool_disabled; audit rows; money
  never float in any response; registry-vs-catalog consistency updated
  (117 − P6 remainder registered).
- Manual verify: record a test payment after confirm, check revenue
  report + Usage; create project + task via MCP, see them in UI.

DONE CRITERIA: 12 tools (+ categories write) built/tested/registered;
money integrity + idempotency proven; docs updated; summary
done/tests/verify/limitations/next step (P6, not started).

DOCS + COMMIT: update docs/MCP.md (§1.2 finance/projects/products rows +
§8 P5 → built), docs/MCP-PROMPTS.md (P5 status), AGENTS.md Current
status — same commit. Separate commit + push for P5 only. Stop; do not
start P6.
```

---

## P6 — Admin / system (13 tools, admin-only, default OFF) — BUILT

> Built 2027-01-02 (backend only): the 12 catalog tools below plus
> `crm_mcp_settings` (MCP meta get/toggle, added to the catalog in
> P6 at the owner's request — the one exception to "no tool changes
> MCP settings", with default-off + admin-only + confirm + floor +
> audit guardrails). Owner-directed deviations from the original
> prompt text below, recorded in docs/MCP.md §3.9 notes: **all** P6
> tools incl. reads are admin-only tier/floor (API keys rejected and
> unlisted, non-admin users likewise); a newly created API key /
> webhook signing secret **is** shown exactly once in the confirmed
> result (stripped from preview/audit/usage/idempotency replay/chat
> history+LLM); business create/update, webhook create/update/
> delete/rotate and email DNS/test-connection actions are included.
> Registry total 118 at P6 (124 now, after Won-deal Paid +
> Smart Links). Tests: `backend/tests/test_mcp_p6.py`.

```text
You are working in the agency CRM repo. Build MCP prompt P6 (admin/
system tools) only. Prerequisites: P0–P5 built, tested, pushed (all
§3.1–§3.8 tools live). crm_health + crm_list_businesses shipped in P0 —
do not duplicate. Do not build resources/prompts/client docs; not P7 yet.

READ FIRST (mandatory): AGENTS.md (always) and BACKEND.md (backend-only;
FRONTEND.md only if Settings → MCP UI must change — it should not;
enabling these tools happens in the existing P0 tab). Read docs/MCP.md
§2.2–§2.3, §3.9–§3.10, §6 rules 6+9, §7.2 (admin/system default OFF).
Follow AGENTS.md non-negotiables (secrets env-only, never returned).
MCP.md wins over this prompt; fix this file in the same commit if they
disagree.

SCOPE — ship exactly these 12 tools over existing settings/admin
services. ALL default OFF at group and tool level (MCP.md §7.2): an
admin must explicitly enable each in Settings → MCP before any client
sees/calls it. Status/metadata only — secrets (API keys, webhook
secrets, SMTP/IMAP/SES credentials, OpenRouter key, tokens) NEVER
returned, logged, or settable via MCP; secret creation/rotation returns
"finish in Settings" for the secret itself.
- Admin §3.9 (8): crm_business_settings (read auto / write admin-only +
  confirm), crm_list_users (read), crm_manage_user_role (admin-only;
  invite/change role/remove membership), crm_email_connections_status
  (read; purpose/assignments/health/DNS, never credentials),
  crm_llm_settings (read / write admin-only; per-task models, budget
  cap, usage/cost — never the key), crm_api_keys_status (read; prefix/
  scopes/expiry/last used), crm_manage_api_key (admin-only; revoke/
  rotate, new secret shown in UI only), crm_webhooks_status (read;
  delivery summary/failures).
- System §3.10 (4): crm_jobs_status (read; worker queues/failures),
  crm_audit_log (read; filterable, incl. MCP calls themselves),
  crm_admin_logs (read; level/source/business/search, deduped),
  crm_clear_admin_logs (admin-only; filtered/all delete, count preview).
Scopes/tiers exactly as MCP.md §3.9–§3.10. admin-only tier: owner/admin
role required, API keys can NEVER satisfy it (even with scopes, even if
the tool is enabled). No MCP tool may change MCP toggles/tiers/settings
(control plane is UI/API only, MCP.md §7.1) — verify no such path exists.
MCP calls cannot create credentials with wider scopes than the caller.

REGISTRY/TOGGLE/USAGE REQUIREMENT: register all 12 tools in the P0
registry — groups Admin/System, read/write, scope, default tier + floor
(admin-only floor where §3 says), default_enabled FALSE. Fresh install /
new business: all 12 unlisted + tool_disabled until explicitly enabled;
enabling is audited. Usage + audit rows for every call incl. denied
admin-only attempts (visible probing), args redacted, secrets absent.

TESTS (run and report actual results):
- Backend pytest: default-off proof (fresh state: 12 tools unlisted,
  direct call tool_disabled; enable one → listed/callable, others stay
  off); admin-only rejects API keys and non-admin users even when
  enabled + scoped; role change/invite/remove audited + permission
  matrix respected per business; business-settings/LLM-budget writes
  confirm + admin-only; secret-scan test: no API key/webhook secret/
  SMTP/IMAP/SES/OpenRouter value in any response, audit row, usage row,
  or log across all 12 tools; api-key revoke/rotate immediate, rotated
  secret absent from MCP response; email-connections status correct
  with zero credential fields; audit-log tool sees MCP calls incl. its
  own; clear-logs preview count exact + confirm required; jobs status
  honest when worker down; cross-business admin scoping (admin of A
  cannot manage B); disabled-after-enable returns to unlisted+rejected;
  registry-vs-catalog consistency now covers all 117 tools.
- Manual verify: with everything default, tools/list shows no admin/
  system tools; enable crm_audit_log only, call it, disable it again;
  check Settings → MCP Usage + audit for the enable/disable/call rows.

DONE CRITERIA: 12 tools built/tested/registered, default OFF proven,
admin-only + secret-absence proven; full 117-tool catalog now shipped;
docs updated; summary done/tests/verify/limitations/next step (P7, not
started).

DOCS + COMMIT: update docs/MCP.md (§1.2 admin/system rows + §8 P6 →
built), docs/MCP-PROMPTS.md (P6 status), AGENTS.md Current status — same
commit. Separate commit + push for P6 only. Stop; do not start P7.
```

---

## P7 — Resources + prompts, client setup docs, hardening — BUILT

```text
You are working in the agency CRM repo. Build MCP prompt P7 (resources,
prompts, client setup, hardening) only — the final MCP prompt.
Prerequisites: P0–P6 built, tested, pushed (all 124 tools live). No new
catalog tools in P7; if hardening finds a tool bug, fix it in this
prompt and note it in docs/MCP.md.

READ FIRST (mandatory): AGENTS.md (always), BACKEND.md AND FRONTEND.md
(hardening may touch both; client docs are docs-only). Read docs/MCP.md
§4 (resources), §5 (prompts), §6, §7, §9 (open questions). Follow
AGENTS.md workflow/non-negotiables. MCP.md wins over this prompt; fix
this file in the same commit if they disagree.

SCOPE — build exactly this:
1. Resources (MCP.md §4), read-only, scope- + toggle-filtered like tools
   (disabled group/tool family = resource unlisted + read rejected):
   crm://business/{id}/schema, /pipelines, /products, /templates,
   /brand-kit, /finance-categories, /automation-triggers, and
   crm://me/permissions. Business isolation identical to tools;
   API-key credentials see only their business. Register resources in
   the P0 registry (name/group/scope/default_enabled) so Settings → MCP
   toggles + usage tracking cover them; resource reads are audited +
   usage-logged like tool calls.
2. Prompts (MCP.md §5): weekly_report, build_automation,
   clean_contacts, campaign_plan, pipeline_review — server-provided
   templates expanding to tool calls under the caller's scopes/tiers;
   prompts grant nothing, never bypass confirm tiers (campaign_plan
   stops before launch, build_automation asks before publish).
   Toggle-filtered + usage-logged like resources.
3. Client setup docs: new docs/MCP-CLIENTS.md with copy-paste setup for
   Claude (Desktop + Claude.ai connector), Codex, and ChatGPT (or the
   hosted clients that actually support remote MCP at build time —
   verify, do not invent UI steps; mark unverified steps as such).
   Cover: creating a scoped per-business API key in Settings, enabling
   master/group/tool toggles in Settings → MCP, endpoint URL, config
   snippets per client, read-only-first recommendation, admin/system
   tools default-off warning, revoking access, troubleshooting
   (401/tool_disabled/forbidden_scope/rate_limited). If a stdio proxy
   (MCP.md §2.1) is needed for local clients, build the thin proxy
   (env CRM_MCP_URL + key, forwards to HTTP, no direct DB) and document
   it; otherwise document HTTP-only and update MCP.md §2.1.
   Resolve/record MCP.md §9 open questions that P7 settles (OAuth vs
   keys, confirmation UX, stdio multi-business, versioning/deprecation
   policy for tool names/schemas — implement the deprecation alias rule
   if adopted).
4. Hardening + load test: auth/scope/toggle fuzzing (malformed JSON-RPC,
   oversized payloads, unknown tools, replayed confirmation tokens);
   rate-limit behavior under burst; concurrent calls + idempotency under
   retry storms; large-list pagination performance (contacts/ledger/
   recipients/logs at realistic volume — report measured p50/p95, do
   not guess); audit/usage write overhead; secret-scan across all 124
   tools + resources (responses/logs/usage); prompt-injection suite
   (email/note/form content instructing sends/deletes/role changes
   executes nothing); dependency + version pinning per BACKEND.md.
   Fix what hardening finds; anything deferred is listed honestly in
   docs/MCP.md + AGENTS.md limitations.

REGISTRY/TOGGLE/USAGE REQUIREMENT: resources + prompts registered,
toggleable, tier/scope-filtered, usage-tracked, and audited exactly like
tools (MCP.md §7). Settings → MCP Usage must show resource/prompt calls
distinguishably from tool calls. No resource/prompt may expose a
disabled tool's data or a secret.

TESTS (run and report actual results):
- Backend pytest: resource list/read scope + toggle + isolation
  filtering; me/permissions accuracy; prompt expansion respects scopes/
  tiers and stops before launch/publish; stdio proxy (if built)
  forwards auth + errors faithfully, no DB access; fuzz cases return
  structured errors, never 500-with-details; load test script + measured
  results recorded (calls/sec, p50/p95, error rate) in the summary and
  docs/MCP.md; full backend suite + frontend build pass; registry-vs-
  catalog consistency covers 124 tools + resources + prompts.
- Manual verify: connect one real client (Claude or Codex) with a
  read-only key, run weekly_report, confirm numbers match the dashboard,
  disable Reporting group and confirm tools/resources vanish, re-enable,
  check Usage dashboard shows the session.

DONE CRITERIA: resources + prompts live and filtered; docs/MCP-CLIENTS.md
accurate and copy-paste usable; hardening/load results measured and
recorded, fixes landed or limitations listed; §9 questions resolved or
explicitly deferred with reason; docs updated; summary
done/tests/verify/limitations/next step (MCP complete; future tools
follow the registry + MCP.md living-document rule).

DOCS + COMMIT: update docs/MCP.md (§1.2 resources/prompts row + §8 P7 →
built, §9 resolutions, load-test numbers), docs/MCP-PROMPTS.md (P7
status), AGENTS.md Current status — same commit. Separate commit + push
for P7 only. Stop and report MCP complete.
```

---

## Prompt index / status

| Prompt | Scope | Tools | Status |
|---|---|---|---|
| P0 | Foundation: endpoint, auth, registry, Settings → MCP API, usage, audit | 2 proof | built (backend) |
| P0.5 | In-CRM chatbot backend on the same registry (confirm pause/resume) | — (uses registry) | built (backend) |
| P1 | Read-only reporting + search | 43 | built (backend) |
| P2 | Contacts/companies/deals/pipelines/products CRUD + bulk | 20 | built (backend) |
| P3 | Email/inbox/campaigns/sequences | 16 | built (backend) |
| P4 | Automations | 10 | built (backend) |
| P5 | Finance/projects/tasks/calendar | 14 | built (backend) |
| P6 | Admin/system (default OFF) | 13 | built (backend) |
| P7 | Resources + prompts, client docs, hardening | — (8 resources + 5 prompts) | built (backend + docs) |

Total catalog tools: 2 + 43 + 20 + 16 + 10 + 14 + 13 + 1 (won-paid)
+ 5 (smart links) = **124**
(`crm_exit_reasons` / `crm_finance_categories` read in P1, write side
extended in P2/P5 — counted once). Design: [`docs/MCP.md`](MCP.md) §3
catalog, §7 admin control & usage, §8 rollout.
