# AGENTS.md — Project Instructions & Status

> Read this file first in every session. Keep it up to date: update **Current
> status** at the end of every phase/task, in the same commit as the work.
> If this file and the code disagree, fix this file immediately.

## Instruction files (routing)

- `AGENTS.md` (this file): overall project, workflow, status. Always read.
- `BACKEND.md`: all backend + security rules. Required for any backend task.
- `FRONTEND.md`: all frontend + design rules. Required for any frontend task.
- Task touches both → read and follow **both** `BACKEND.md` and `FRONTEND.md`.
- Update the applicable file(s) whenever rules, architecture, or decisions change.
  Never replace `BACKEND.md`/`FRONTEND.md` with generic versions.

## Project

Multi-business agency CRM + project management system, replacing
FluentCRM + FluentBoards, with AI.

- Businesses: **Khutbif AI**, **Sellwithmi**, **Agency Services**; more must be
  addable without code changes. Each business is managed separately, with a
  global (all-businesses) dashboard on top.
- Core modules: contacts/companies (tags, lists, custom fields, segments),
  multiple sales pipelines per business (Kanban, add/delete/reorder stages),
  products/plans with prices on deals, contact finance (subscriptions,
  invoices, payments, LTV, MRR), cold-email sequences + unified inbox +
  campaigns, automations, projects/tasks, AI (OpenRouter), per-business API
  contact sync, user roles/permissions, PWA.
- Specific-business dashboard must include a funnel chart (count/
  conversion/lost/avg-days/MRR per pipeline stage) + lost counter; the
  All Businesses dashboard has neither and fetches no funnel analytics
  (revenue/cashflow/KPIs/forecast/Insights). Lost-reason analysis with
  AI summary lives in Dashboard Insights (both contexts).
- Design reference: approved UI mockups (agency dashboard, pipeline Kanban,
  contact finance, cold-email inbox), Sellwithmi colors — charcoal `#2E2E2E`,
  green `#00B14F`, off-white `#F7F7F7`, mint `#E3FAF5`. Tokens in `FRONTEND.md`.

## Core data flow (never merge these)

```text
Contact/Company → Deal (sales Kanban, product line items with prices)
  → Won → Project/Tasks (delivery Kanban) + Subscription/Invoice
  → Payments → Revenue reports (total, recurring/MRR, per contact/business/person)
```

- Person stored once; tags/lists/lifecycle/consent/deals are per business.
- Every deal stage change writes immutable stage history. Lost/disqualified/
  archived/deleted deals require an exit reason (+ optional note/competitor).
- Payments are the source of truth for collected revenue. AI summarizes
  numbers from the database; it never invents counts.

## Stack (locked — ask before changing)

- Backend: Python, FastAPI, SQLAlchemy 2, Alembic, Pydantic, PostgreSQL.
- Frontend: React + TypeScript (.tsx), Vite, Tailwind, TanStack Query,
  React Router, dnd-kit, Lucide, Recharts/ECharts.
- Redis + ARQ/Celery worker (email, IMAP sync, automations, AI jobs).
- S3-compatible storage (MinIO locally), Docker Compose local dev,
  Mailpit for local email, vite-plugin-pwa.
- AI: OpenRouter, backend only. Key in backend `.env`, never in frontend/prompts.
- Tests: pytest, Vitest, Playwright.

## Non-negotiables

1. Every business-owned table has `business_id`; every query is business-scoped
   and permission-checked on the backend. Cross-business access must be
   impossible and covered by tests (see `BACKEND.md` §2).
2. Money = integer minor units + currency. Never floats. Price snapshots on
   deal line items/subscriptions/invoices.
3. Secrets only in environment variables; `.env.example` maintained; never
   commit real keys or expose them in logs/reports.
4. Alembic migration for every schema change. Soft-delete important records.
5. Email/AI/automation external actions: human approval unless a narrow,
   explicitly authorized automation covers them. Suppression/unsubscribe
   always honored. Jobs idempotent (no duplicate emails/payments).
6. No fake data, placeholder features, fake success states, or invented
   endpoints/fields. Verify API contracts and library versions.
7. Small, reviewable steps. One phase at a time; stop and report at phase end;
   do not start the next phase without instruction.
8. Never claim tests/checks passed unless actually executed. Report
   assumptions, limitations, and risks honestly.

## Workflow

1. Read this file + applicable `BACKEND.md`/`FRONTEND.md`. Inspect existing
   code/components before creating new ones; reuse over duplication.
2. Implement only the requested phase/task scope. Note ambiguities: choose the
   simplest sensible option, record it under **Decisions**, continue — unless
   it has major security/data/compatibility impact, then ask first.
3. Run relevant tests, lint, type checks, and build. Fix failures; never
   weaken tests or security checks to pass.
4. Update **Current status** below (+ `BACKEND.md`/`FRONTEND.md` if rules
   changed) in the same commit. Summarize: done, test results, how to verify,
   limitations, next step.

## Commands

- Run everything (Docker): `cp .env.example .env && docker compose up --build`
- Backend local: `cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
- Backend run (SQLite): `DATABASE_URL=sqlite:///./agency_crm.db .venv/bin/uvicorn app.main:app --reload --port 8000`
- Frontend local: `cd frontend && npm install && npm run dev` (http://localhost:5173)
- Backend tests: `cd backend && .venv/bin/python -m pytest -q`
- Frontend build/typecheck: `cd frontend && npm run build`
- Migrations: `cd backend && DATABASE_URL=<url> .venv/bin/alembic upgrade head`
- Bootstrap (manual first run only, never on deploy): `cd backend && DATABASE_URL=<url> .venv/bin/python -m app.bootstrap` (owner + businesses + defaults, no samples). One-time fresh wipe: `python -m app.reset_fresh --yes` (manual only).

## Repo map

- `backend/app/` — FastAPI app: `main.py`, `config.py`, `db.py`, `models.py`,
  `permissions.py`, `security.py`, `schemas.py`, `deps.py`, `audit.py`,
  `mcp_registry.py`/`mcp_service.py`/`mcp_tools_read.py`/`mcp_tools_write.py`/`mcp_tools_email.py`/`mcp_tools_automations.py`/`mcp_tools_finance_projects.py`/`mcp_tools_admin.py`/`mcp_resources.py` (resources+prompts)/`mcp_stdio.py` (stdio proxy)/`chat_service.py` (MCP + chatbot, one registry), `routers/mcp.py`, `routers/auth.py`, `routers/admin_logs.py` (+ `system_log_service.py` capture/redaction/retention),
  `routers/businesses.py`, `routers/contacts.py`, `routers/deals.py` (+ `deal_payments.py` won-deal payment service),
  `routers/finance.py` (+ `finance_ledger.py` ledger/categories/analytics aggregates, `finance_import.py` CSV/XLSX parser), `routers/analytics.py`, `routers/email.py`, `routers/email_connections.py` (+ `email_connections_service.py`), `routers/inbox.py`, `routers/automations.py`, `routers/projects.py`, `email_service.py`, `inbox_service.py`, `automation_service.py`, `project_service.py` (templates/tasks/recurring/overdue scan), `bootstrap.py` (manual), `reset_fresh.py` (manual wipe), `worker.py` (email queue + replies + mailbox sync + automations + overdue tasks)
- `backend/alembic/` migrations; `backend/tests/` pytest suite
- `frontend/src/` — `main.tsx`, `components/Shell.tsx` (+NavGuard, `lib/navigation.ts` nav matrix), `pages/` (Dashboard (+Insights/funnel/lost/forecast),
  Contacts, Pipeline (+Products/ContactDeals), Finance (+ContactFinance), Email, Inbox, Automations, Projects (+ContactProjects/TaskDrawer),
  Settings, AuthPages, Empty), `lib/api.ts`, `lib/auth.tsx`, `index.css` (tokens)
- `docs/` — spec, sequential prompts, color theme, `ui/` mockups,
  `PERMISSIONS.md`, `ARCHITECTURE.md`, `DECISIONS.md`, `PROGRESS.md`,
  `MCP.md` (living MCP + chatbot design/status tracker — update its status
  table in the same commit whenever app features or MCP tools change),
  `MCP-CLIENTS.md` (Claude/Codex/ChatGPT setup) and
  `MCP-PROMPTS.md` (sequential P0–P7 build prompts; one tool registry powers
  external MCP clients and the in-CRM chatbot)
- `docker-compose.yml`, `.env.example`, `README.md`
- `AGENTS.md`, `BACKEND.md`, `FRONTEND.md` — instruction files (repo root)

## Current status

- Users + User Roles module (2027-01-02, migration 0027): All Businesses
  -> Settings -> Users and Settings -> User Roles, admin only
  (users.manage / roles.manage); per-business Team UI removed (legacy
  member endpoints kept, syncing global role/access). One global role per
  user (users.role_key -> user_roles, DB-configurable permission matrix
  by menu group View/Create-Edit/Delete/Configure; custom roles
  create/clone/delete with in-use/system guards). System roles:
  Owner/Admin (all), Manager (all except core settings: LLM ai.manage,
  Email SMTP email.accounts.manage, Logs, MCP, Users/Roles, API keys,
  business/settings manage), CFO (Manager minus marketing create/send:
  email.edit/send, automations.edit, email.brand.manage; view-only
  campaigns, inbox + finance full), Sales/Team/Finance/Viewer kept.
  Business access is per USER (business_access_all default for new
  users, else selected businesses; Membership rows = allowed set,
  Membership.role synced to global role so REST + MCP permission checks
  enforce the matrix; nav uses server permissions from /me). Users:
  list/search, add/invite (payload role+access), edit name/email/role/
  access, temporary password (force change next login, sessions
  revoked), password recovery email via system SMTP, 2FA reset, revoke
  sessions, deactivate/reactivate, last login, pending invites
  resend/revoke, effective-access preview, last-admin + self-demote/
  deactivate guards, Admin cannot lose users/roles permissions, audit
  log on all changes. Migration derives global role = highest legacy
  membership (owner -> admin), access from existing memberships
  (access_all only for admins already in every business).

- Global fallback model (2027-01-02, migration 0026): Settings → LLM
  has a global fallback model (All Businesses) + optional per-business
  override (replaces global for that business). Every AI task +
  chatbot/copilot resolves a deduped chain primary -> per-task
  fallback -> global fallback (max 3 models, resolve_task_config
  model_chain). Fallback triggers on provider error/429/5xx/timeout/
  model-unavailable/invalid output or tool call; NEVER on auth
  (401/403) or budget/payment (402 + local budget cap) errors.
  Chatbot fallback happens inside call_chat_tools before any tool
  executes (SSE status stage=fallback), so streamed turns never
  duplicate tool side-effects. Usage log rows that answered via
  fallback carry fallback_from + fallback_reason; Settings usage list
  + task test result show them. UI: picker with catalog pricing
  (fixed prompt_price_per_1m_usd field), chain explanation, Test
  fallback model button (POST businesses/{id}/ai/test-model, exact
  model, no chain). MCP crm_llm_settings get/update fallback_model
  (global + business). Tests: test_llm_settings +5 (chain order,
  dedupe/business override, 429, no-fallback-on-auth, chatbot invalid
  tool call, test-model endpoint/permissions).

- Branding/logo (2027-01-02): Geráld's SellWithMI company logo recreated
  as clean vector geometry (green MI mark: pillars + inverted triangle,
  white arch caps, eyes/smile; "CRM" as small badge, company branding
  primary). `frontend/src/components/Logo.tsx` (LogoIcon/LogoInline/
  LogoLockup, dark+light variants) used in sidebar, auth pages, public
  booking; static `frontend/public/logo-{dark,light,icon}.svg` +
  `favicon.svg`; index.html favicon svg/png16/32 + apple-touch 180,
  theme-color charcoal; manifest svg + 192/512/maskable icons, charcoal
  splash bg; offline.html mark. `scripts/generate_icons.py` +
  `frontend/scripts/generate_icons.py` draw the mark with Pillow
  (supersampled, maskable safe padding) so Docker build regenerates PNG
  icons — binaries stay gitignored. Verified: frontend 65 node tests,
  build passes, preview sheet + sidebar/login mock screenshots.

- Smart Links frontend + MCP (2027-01-02, not pushed): backend had
  landed earlier (routers/smart_links.py, smart_link_service.py,
  migration 0025 — /s/<slug> signed per-contact URLs, bot/invalid
  clicks redirect with no actions, {{smart_link:slug}} +
  href="smartlink:slug" send-time substitution). Now: Email ->
  Smart Links tab (single business only, hidden in All Businesses
  like campaigns/sequences; components/SmartLinks.tsx +
  lib/smartLinks.ts) with search, clicks/human/unique/last-clicked,
  active pause/activate, create/edit form (slug auto from name,
  actions builder with real tag/list/automation/sequence/pipeline/
  stage/custom-field/member pickers, webhook secret write-only
  "***" keep/remove), inline delete confirm, copy placeholder +
  public URL, per-link stats (total/human/bot/unique/invalid, by
  source/device, recent clicks with contact/source/device/bot/
  deduped/actions executed), empty/loading/error+retry states.
  Block-editor Smart link picker in button/image/product link
  fields + rich-text link panel sets href to the
  {{smart_link:slug}} placeholder (the form the design compiler +
  canvas sanitizer accept; smartlink: would be stripped/rejected);
  design_checks treats it as ok, not placeholder; editor API
  unchanged (automation embed untouched). MCP +5 tools (124 total):
  crm_list_smart_links + crm_get_smart_link_stats (email.view),
  crm_create/update_smart_link (email.edit auto),
  crm_delete_smart_link (email.edit confirm floor) in
  mcp_tools_email.py over the REST router/service; docs/MCP.md
  catalog/counts + MCP-CLIENTS/MCP-PROMPTS stale 118 fixed.
  crm_create_deal into a Won stage now accepts payment_* (REST
  DealIn parity; paid/partial on open stage rejected, preview
  shows due/paid/outstanding). Verified: backend MCP suites
  112 passed (incl. new tests/test_mcp_smart_links.py 4),
  test_smart_links.py 10 passed alone (stateful suites collide on
  a shared DB — known pattern), frontend npm test 65 passed
  (incl. scripts/smart-links.test.mjs 5), build passes; live
  click-through (SQLite bootstrap + seeded link + signed human/bot
  clicks, vite + headless Chromium): Smart Links tab 18/19 (the
  1 fail is pre-existing shell mobile overflow, identical on
  Campaigns), editor picker 7/7 (button + text link href =
  placeholder). Gerald: redeploy (migration 0025), Email ->
  Smart Links, insert via template/campaign editor Smart link
  picker.

- Email tab UI/UX overhaul (2027-01-02, not pushed): template editor,
  campaign wizard and cold-sequence editor are full-screen portaled
  workspaces (sticky header back/name/visibility/autosave/Send test/
  Save/Save & close; left block palette, center canvas, right inspector
  Block/Email settings/context tab; Edit|Preview desktop/mobile in
  place; Checks drawer; Raw HTML/Starters/Brand kit/Saved blocks/
  Import/Media/History in a More overflow menu). Same EmailBlockEditor
  reused in campaign/sequence/template/automation-panel (embed API
  unchanged, verified live) and lite footer/signature. Audit fixes:
  canvas HTML sanitized client-side (sanitizeCanvasHtml, stored-XSS via
  another user's design JSON), campaign saveDraft single-flight queue
  (no duplicate drafts/launches, pending-disable), review-step error +
  Retry (was infinite skeleton), scheduled_at timezone conversion both
  ways + backend email iso() emits UTC offset (naive was parsed local),
  pace fields and preheader can be cleared, list actions pending-
  disabled, error+retry states across Email tabs, stale compile
  responses dropped, autosave single-flight. Verified locally (SQLite +
  vite + headless Chromium, fake OpenRouter + SMTP sink): templates
  18/19 (1 QA-data flake), campaigns 15/15, sequences/footer/tabs/tools
  23/24 (All-Businesses guard is the intended select-business state),
  review-error/media/automation-embed/mobile 14/14; frontend npm test
  60 passed, build passes; backend email suites pass on a fresh DB
  (foundation+block-editor+templates/footer 22, phase7 10, paced 15,
  inbox 10 — suites are stateful, slug collisions on a reused DB).
  Backend touched: routers/email.py iso() only. Gerald: redeploy, open
  Email -> Templates -> Edit (full-screen workspace), campaign wizard
  Content step, Cold sequences -> Edit.

- Auth refresh race fix (2027-01-02, not pushed): expired access
  token no longer surfaces as "Not authenticated" mid-session.
  Frontend lib/api.ts refreshes single-flight on 401 "Not
  authenticated" and retries the request once (parallel requests
  share one refresh; a request sent before the refresh finished
  retries without rotating again; credential 401s — login/2FA/
  password-reset — never refresh; only a rejected refresh token
  clears the session via setAuthFailureHandler, transient refresh
  failures keep the user signed in). Chatbot SSE raw fetch does the
  same refresh+retry once, never replays a turn via the plain
  endpoint after any SSE event/tool activity (no duplicate tools/
  approvals), and drops in-flight send/confirm responses after a
  business switch. Backend routers/auth.py: presenting the same
  refresh token within the reuse grace window (parallel tabs/
  rotation race) succeeds without nuking the session; reuse after
  the grace window is still theft (sessions revoked); logout
  revocation is never grace-resurrected. Tests:
  backend/tests/test_auth_refresh_race.py (6),
  frontend/scripts/auth-refresh.test.mjs (7, in npm test).

- Projects bugfix sweep (2027-01-02, not pushed): silent-fail
  validation and cascade bugs fixed — blank names/colors/currencies
  and huge/negative money rejected 422 (frontend lib/projectForms.ts
  validates before submit with inline errors, scripts/projects.test.mjs
  in npm test), PATCH explicit nulls 422 not 500, start<=due checked,
  project create defaults owner to creator and PATCH members keeps
  owner a member, delete task/project cascades subtasks/timer/
  dependencies, stage delete move-to-done completes + guards,
  task status/stage stay in agreement, template due_at honored +
  malformed template rejected, time-entry validation + running-timer
  delete guard, recurring spawn skips missed slots, filter/date/
  limit validation, attachment content-type canonicalized,
  whitespace checklist/comment rejected. Tests:
  backend/tests/test_projects_bugfix.py (14) + frontend projects
  form tests (6).

- Automation buttons (2027-01-02, frontend, not pushed): Automations
  header "Process due waits" / "Run scheduled scans" show human
  results ("Resumed N waiting enrollments" / "No waits were due" /
  "Scans started N runs") instead of raw JSON, with explanatory
  titles and pending-disabled state; list cards get clear
  Activate/Pause, Open builder, Test / enroll, Clone and delete
  actions with publish/clone/delete errors surfaced inline (activate
  failure points to the builder to fix validation).

- Won-deal Paid backend + frontend + MCP (2027-01-02, not pushed, migration 0024): won deals carry payment_status
  unpaid|partial|paid + method/paid_at; marking paid/partial creates
  a real succeeded Payment (source='deal') so collected/profit/
  ledger/contact finance move, recurring lines get an active
  won_deal subscription (MRR, first period in collected), partial
  leaves outstanding on the deal, unpaid won deals are filterable
  (payment_status=won_unpaid|outstanding on list/board) and count in
  finance/dashboard outstanding unless an open invoice already does.
  Edit/reverse voids the deal payment + cancels subscriptions;
  invoice payments reconcile/top-up instead of double-counting.
  Endpoints: move/create payment_* payload, POST
  deals/{id}/payment-status, POST deals/bulk-payment-status
  (deals.edit only, audited). Service app/deal_payments.py; rules in
  BACKEND.md "Won-deal Paid". Frontend Pipeline: drag-to-Won asks
  Unpaid/Partially paid/Paid (+ amount/date/method, cancel = no move),
  Paid/Partial/Unpaid badges with outstanding on cards, won-unpaid
  (outstanding) board filter, bulk select won deals -> Mark paid,
  deal drawer payment edit. MCP: crm_mark_deal_won accepts payment_*
  args, new crm_set_deal_payment_status (confirm, deals.edit,
  registry 118 -> 119 tools), crm_search_deals payment_status filter
  incl won_unpaid/outstanding, move-out-of-won/lost/delete reverse
  the payment like REST. Tests: backend/tests/test_won_deal_paid.py
  (12), backend/tests/test_mcp_won_paid.py (5); docs/MCP.md updated.

- QA sweep live click-through (2027-01-02): every route in All +
  specific business, Settings LLM/MCP/Email wizard/Logs/API keys,
  Assistant chat (fake OpenRouter), automation canvas + all node
  panels incl. Send-custom-email drag-resize (860->1060px, persisted),
  Finance Sheet keyboard edit+Save, campaign wizard incl. paced plan,
  contacts bulk bar, inbox add-to-pipeline, funnel Won/Lost, nav
  transitions (shell persists), external MCP client (initialize,
  103 tools, read, confirm-tier delete, disabled-tool rejection).
  Bugs fixed: (1) Settings->MCP first load 500 — parallel requests
  raced lazy singleton insert (MCP + AI settings now savepoint/re-read);
  (2) OpenRouter httpx inherited proxy env, malformed NO_PROXY broke
  all AI calls — trust_env=False; (3) funnel API returned Lost stage
  and exit-only lost deals inflated snapshot counts while Lost counter
  missed them — stages end at Won, lost counter covers all lost deals;
  (4) header timer pill polled a non-existent global endpoint (404
  every 30s) — GET /api/v1/time-entries/timer/current returns
  {"timer": null|entry}; (5) MCP usage counted confirmation previews
  as errors — previews log success with error_code=
  confirmation_required; (6) automation condition legacy aliases
  (lifecycle etc.) showed "unknown field" — normalized in builder;
  (7) campaign Continue disabled with no hint when name empty — hint
  added. Regression tests: backend/tests/test_qa_sweep.py + funnel/
  chatbot assertions updated. Pass 2 (same day): LLM per-task Test,
  MCP toggles, Logs delete, API keys rotate/revoke UI, contacts bulk
  Organize menu, inbox duplicate-deal warning (409 dialog), Finance
  Save & Close, campaign Save-as-draft verified. Bug fixed: opening
  an unconfigured send_email panel defaulted to custom mode and the
  block editor autosaved its "Write something…" starter, so Publish
  succeeded and would send placeholder text — panel defaults to
  template mode unless custom content exists; backend validation
  treats placeholder-only bodies as empty and custom email requires
  a subject. First QA push: 978c39d.

- Navigation white-flash fix + transitions (2027-01-02, frontend
  only): root cause was the top-level Suspense in main.tsx wrapping
  the whole Shell, so a lazy route chunk unmounted sidebar/header
  and flashed the fallback; pages also showed plain "Loading…" text.
  Now Suspense lives inside Shell (content area only, layout-shaped
  PageSkeleton per route via lib/pageSkeleton.ts), public routes have
  their own boundary, nav hover/focus/touch prefetches route chunks,
  thin green top progress bar (120ms delay) during route/data load,
  180ms fade+6px page-enter (key=pathname, reduced-motion safe),
  QueryClient staleTime 30s so revisits render cached content and
  refetches keep previous content. All page-level loading text
  standardized to shared components/PageLoading.tsx skeletons
  (dashboard/table/board/cards/detail/settings/chat + table rows).
  Verified: frontend build, node tests 44 (incl. page-loading).
  Gerald: redeploy + hard refresh, navigate Dashboard/Contacts/
  Pipeline/Settings — shell stays, no white flash.

- Chatbot money + live-status chat UI (2027-01-02): money presented to
  models is annotated (`app/money_format.py`): every int *_minor in MCP
  tool results/previews, chatbot tool messages and copilot/briefing
  prompts gains a *_formatted sibling (1000000 HUF minor = "10,000 HUF",
  never 1,000,000) and prompts carry the minor-unit rule; raw minor kept
  for machines. Chat SSE: POST .../chat/stream + .../chat/confirm/stream
  emit status (thinking/selecting_tool/running_tool/waiting_approval/
  writing) + tool_result (duration_ms, formatted-money summary) + final;
  non-stream endpoints unchanged. Assistant + Copilot drawer are real
  chat UIs (bubbles, timestamps, safe markdown, live activity, collapsible
  friendly tool cards; no Numbers:/Proposed: debug lines, suggestions are
  chips). Verify: Assistant ask revenue (formatted, not x100), watch
  Thinking -> tool -> Writing; copilot drawer same.

- Crash fix React #130 (2027-01-02, frontend only): the Assistant
  (`chat`) nav item added with the chatbot had no entry in Shell's
  NAV_ICONS, so every page in a specific-business context rendered an
  undefined icon component and hit the error boundary. Fixed: `chat: Bot`
  icon, `NavItemId` union type + `Record<NavItemId, LucideIcon>` (missing
  icon is now a compile error), `?? Sparkles` fallback at all render
  sites, node regression test asserting NAV_ICONS keys == NAV_ITEMS ids.
  Verified: frontend build + node tests 32 passed; local backend health/
  login + frontend serve smoke. Gerald: redeploy in Easypanel, hard
  refresh (service worker may serve the old bundle once).

- All Businesses dashboard: funnel removed (2027-01-02, frontend only,
  not pushed, no migration/backend change): the standard All-Businesses
  `FunnelSection` (business+pipeline selectors, funnel + Lost counter,
  funnel CSV) is gone from `pages/Dashboard.tsx`; All is KPIs, collected
  revenue by business + share, FinanceAnalytics cashflow, forecast, top
  customers/upcoming/activity/tasks/AI briefing and Insights (incl.
  lost-reason breakdown + AI rejection summary). Analytics audit: All
  fetches only dashboard/forecast/lost-reasons (Insights) — no
  pipelines/funnel fetch. `components/PipelineFunnel.tsx` is now
  specific-business-only (dead standard variant/compact/business
  selector removed; hero rendering, current-snapshot default, pipeline
  memory, CSV export and Lost counter unchanged) and renders/fetches
  nothing if mounted in All context (queries disabled, returns null
  after hooks). Verified: frontend build passes (strict TS), node
  tests 31 passed. Next: parent pushes; Gerald verify All dashboard has
  no funnel/lost counter and a specific business still shows both.

- MCP P7 resources/prompts + client docs + hardening (2027-01-02,
  backend + docs + small frontend, not pushed, no migration):
  **MCP build complete (P0-P7)** - 118 tools + 8 resources + 5
  prompts. Resources (`backend/app/mcp_resources.py`): schema/
  pipelines/products/templates/brand-kit/finance-categories/
  automation-triggers per business + `crm://me/permissions`;
  prompts: weekly_report/build_automation/clean_contacts/
  campaign_plan/pipeline_review. Same auth as tools (scope + role +
  master/channel/group/resource toggles via `resource:`/`prompt:`
  keys in mcp_tool_settings; admin API + crm_mcp_settings list/
  toggle them; usage rows tagged kind=resource/prompt; cross-
  business URI = not_found; campaign_plan stops before launch,
  build_automation asks before publish, unavailable tools named).
  Client docs `docs/MCP-CLIENTS.md`: Claude Desktop via stdio proxy
  (`backend/app/mcp_stdio.py`, one key/business per instance),
  Codex HTTP bearer env var or stdio; Claude.ai/ChatGPT hosted
  connectors unverified (no OAuth server yet, documented honestly).
  Settings API-key UI now offers MCP scope bundles (read-only/
  sales/full/mcp). Hardening: confirmation tokens single-use
  (replay -> confirmation_expired), POST /mcp 10 MB body cap (413),
  malformed JSON-RPC structured errors + generic internal_error,
  GET /mcp 405, locked/bounded rate limiter, listing settings
  preload (was ~3 queries x 118 tools), API-key auth commits usage
  update immediately (no lock held during execution), endpoint DB
  dispatch in threadpool (was blocking the event loop). Load
  (`scripts/mcp_load_test.py`, single uvicorn/SQLite): mix 100@10
  57 req/s p50 56ms p95 889ms 0 errors (before fixes: >120s timeout,
  database-locked + 37% transport errors); dashboard 30@5 p50 118ms
  p95 420ms. Deferred: OAuth, audit/usage write batching, Postgres
  load at volume (docs/MCP.md section 8/9). Tests:
  `backend/tests/test_mcp_p7.py` (11); full backend pytest 325
  passed; frontend build passes. Next: parent pushes; Gerald
  manual verify with a real client + read-only key (weekly_report
  vs dashboard, disable Reporting group, check Usage).

- MCP P6 admin/system tools (2027-01-02, backend only, not pushed,
  no migration, no frontend): 13 tools in
  `backend/app/mcp_tools_admin.py` (12 catalog + `crm_mcp_settings`
  meta added to catalog; registry total 118, catalog 118 - full
  catalog shipped, P7 resources/prompts remain). ALL P6 tools incl.
  reads admin-only tier+floor, default OFF (group enable alone never
  exposes; explicit tool enable; API keys rejected AND unlisted,
  non-admin users likewise via can_satisfy_tier; proof tools keep
  auto/default-off). Businesses get/create/update, users list/
  invite/role/remove (last-owner/self/non-owner-owner guards, invite
  token email-only), email status/health/DNS/test (never
  credentials/usernames), LLM global+business get/update (key never
  shown/settable), API keys list/create/rotate/revoke + webhooks
  list/create/update/delete/rotate (new secret shown exactly once;
  stripped from preview/audit/usage/idempotency replay/chat history+
  LLM, chatbot direct response only; scopes capped by caller role),
  jobs (exact DB counts, worker unknown_no_heartbeat), audit/admin-
  logs search + clear (scoped to admin businesses + global rows),
  MCP meta get/set master/channel/tool/group (floors enforced).
  Latent chatbot bug fixed: PendingConfirmation.args collided with
  BaseException.args (approve with args was broken); now tool_args.
  Tests: `backend/tests/test_mcp_p6.py` (12); P0-P5 count/write/
  listing assertions updated to 118/61. Docs: docs/MCP.md
  status/1.2/3.9-3.10/6/7/8, docs/MCP-PROMPTS.md P6 built (13),
  BACKEND.md MCP P6 section. Full backend pytest: 314 passed.
  Next: P7 resources/prompts/hardening (not started); parent pushes.

- MCP P5 finance/projects tools (2027-01-02, backend only, not
  pushed, no migration, no frontend): 14 write tools in
  `backend/app/mcp_tools_finance_projects.py` (thin adapter over
  finance/projects router helpers + project_service; imported by
  `mcp_registry.py`), registry total 105, catalog 117 (P5 added
  `crm_manage_invoice` + `crm_import_ledger` to the catalog;
  `crm_finance_categories` write side dual-mode). Finance 8
  (ledger create/update/delete/bulk-atomic/import-execute,
  subscription create/update/pause/resume/cancel/change-plan with
  exact MRR preview, invoice create/update/send-mark-sent-only/
  mark-paid-records-payment/void, record payment) all confirm floor
  + required idempotency (replay/external_id never double-counts),
  strict integer minor units (floats rejected), automatic payments
  annotation-only/undeletable. Projects 6 auto except booking
  confirm (project blank/template/from-deal, update, task
  create/update-complete-move-assign-comment-checklist-delete,
  log time manual + one-running-timer, booking page slug-unique).
  Calendar event = task with start_at/due_at (no calendar entity).
  Project/time money needs finance.view to set, stripped without.
  Tests: `backend/tests/test_mcp_p5.py` (17); P0-P4 count
  assertions updated to 105. Docs: docs/MCP.md status/1.2/3.7-3.8/
  7.2/8, docs/MCP-PROMPTS.md P5 built (14 tools), BACKEND.md MCP P5
  section. Full backend pytest: 302 passed. Next: P6 admin/system
  (not started); parent pushes.

- MCP P4 automations tools (2027-01-02, backend only, not pushed, no
  migration, no frontend): 10 write tools in
  `backend/app/mcp_tools_automations.py` (thin adapter over
  automation_service validation/engine + routers.automations
  serialize; imported by `mcp_registry.py`), registry total 91,
  catalog 115. Tools: create-from-description (confirm, server-side
  OpenRouter `automation` task, validated DRAFT only, never
  auto-publishes, not_configured honest, structurally invalid AI
  graph saves nothing), create (auto, draft-only), update (auto,
  partial/full graph, pause-first live edits), edit nodes (auto,
  add/remove/replace/duplicate/move by step path incl. branch/wait
  columns, config merge with null-clear incl.
  sending_account_id/subject_override), edit conditions (auto, entry
  rows/groups + branch/goal node conditions), publish (confirm,
  structured node-pinned validation errors block, exact audience
  reach + optional sample simulate in preview), pause/resume
  (confirm, resume re-validates, waiting enrollments held), enroll
  (confirm + send rate + required idempotency, active-only, exact
  eligible/skipped-conditions/skipped-reentry counts), clone
  template/existing (confirm, draft), delete (confirm, soft).
  Validate/simulate/runs/stats are the P1 reads (not duplicated).
  Canvas steps JSON round-trips losslessly (branch/wait-for-event/
  goal/send_custom_email). Tests: `backend/tests/test_mcp_p4.py`
  (12: catalog, listing/disabled, structured graph + invalid/publish
  blocked, NL fake-AI draft + validate/simulate, NL not-configured/
  invalid AI, update/node/condition edits, publish/pause/enroll
  flow, pause holds waiting, clone/delete, permission/scope/
  isolation, chatbot confirm pause, audit redaction); P0-P3 count
  assertions updated to 91. Docs: docs/MCP.md status/1.2/3.6 (15
  tools)/8 + Q2 resolved, docs/MCP-PROMPTS.md P4 built (10 tools),
  BACKEND.md MCP P4 section. Full backend pytest: 285 passed.
  Next: P6 admin/system (not
  started); parent pushes.

- Automation builder UI deep review + fix (2027-01-02, not pushed, no
  migration): node-config panel is drag-resizable (left-edge handle,
  320-1180px + viewport cap, keyboard arrows/Home, double-click reset),
  normal (400px default) and email-editor (860px default) widths
  remembered per user in localStorage (lib/automationPanel.ts, node
  tests), full-screen expand toggle for email steps (Esc exits), phones
  get a bottom sheet. EmailBlockEditor layout is container-query based
  (settings column only >=760px container) so it works in the panel,
  campaigns, sequences and templates alike. Every step/trigger config
  reviewed vs automation_service: trigger labels/descriptions + product/
  campaign/sequence filters, all condition fields with grouped pickers
  (owner/company/pipeline by name, multi-select "is one of", custom
  dropdown/checkbox), wait days/hours/minutes + timezone-correct until,
  send-email explicit Template/Custom mode + sender picker (campaign
  identities, default fallback) + subject override, create-deal owner,
  move/won stage matched by name in the deal pipeline (lost stages
  hidden for move), mark-lost competitor, custom-field
  dropdown/multi/date/url, sequence inactive warning, webhook payload
  preview + secret generator, AI action explanations, searchable insert
  palette with descriptions, move up/down bounds, groups-only entry
  gate node, Automations page human process results + searchable
  test/enroll contact picker. Backend: chosen template is authoritative
  (stale custom subject/body in config never overrides it;
  subject_override only), publish validation adds sender/owner/AI/
  notify/score/task bounds. Tests: frontend build + node tests (31,
  incl. 4 panel), backend automation suites 23 passed (incl. 2 new
  test_automation_ui_review). MCP P4 exposes sending_account_id/subject_override (below). Next: parent
  pushes; Gerald click-through (drag panel, custom email full screen).

- MCP P3 email/inbox/campaigns/sequences tools (2027-01-01, backend
  only, not pushed, no migration, no frontend): 16 tools registered
  in `backend/app/mcp_tools_email.py` (thin adapter over email/inbox
  router helpers + campaign_service/email_service/ai_service;
  imported by `mcp_registry.py`), registry total 81. Email 9
  (create campaign draft/update incl. duplicate/archive + launched
  pace edit, preview campaign rendered+checks+audience, send test
  ≤5, launch, pause/resume/cancel, upsert sequence, enroll/stop,
  upsert template), inbox 7 (summarize ai.use+inbox.view, draft reply
  AI/template/manual never sends, send reply reply/forward/compose,
  triage assign/labels/snooze/note, classify manual/AI,
  conversation-to-deal confirm + duplicate check, suppress/
  unsuppress). Design JSON object-or-string server-recompiled;
  audience/pace previews exact (suppressed/unsubscribed/already-sent
  breakdown, campaign pace AND account cap lower wins, finish
  estimate); send/launch/enroll/reply confirm floor + send rate
  5/min + required idempotency key (server generates+echoes when
  omitted, replay no duplicate mail); suppression rechecked at
  preview and execution, system identity blocked, thread content
  untrusted (injection sends nothing), chatbot shares registry with
  confirm pause. Tests: `backend/tests/test_mcp_p3.py` (16: catalog,
  listing/disabled, template design/privacy, draft→preview→update/
  duplicate, test-send confirm/idempotent/suppression, paced launch/
  pause/resume/cancel, disabled-after-preview + system identity,
  sequence enroll/stop, draft never sends + AI/not-configured, send
  reply guardrails, triage/classify/summarize, conversation-to-deal,
  suppress excludes, permission/scope/isolation, chatbot, send rate
  limit + audit redaction); P0/P1/P2 count assertions updated to 81.
  Docs: docs/MCP.md status/§1.2/§3 notes/§8, docs/MCP-PROMPTS.md P3
  built, BACKEND.md MCP P3 section. Full backend pytest: 271
  passed. Next: P6 admin/system (not started); parent pushes.
- MCP P2 contacts/deals write tools (2027-01-01, backend only, not
  pushed, migration 0023, no frontend): 20 write tools registered in
  `backend/app/mcp_tools_write.py` (thin adapter over contacts/deals/
  public-API router logic; imported by `mcp_registry.py`), registry
  total 65. Contacts 11 (create find-or-create/update/delete-soft
  confirm/bulk-upsert ≤500 confirm/bulk-actions tag-list-lifecycle-
  owner-delete confirm/manage tags/manage lists/manage segments/
  upsert company/add note/merge confirm), deals 9 (create/update/
  move-open-stages/won confirm/lost+exit-reason confirm/delete
  confirm/manage pipelines+stages confirm/line items/upsert product
  confirm — product pulled forward from P5; catalog now 113 tools).
  `crm_exit_reasons` is dual-mode (list read deals.view auto;
  create/update/delete write pipelines.manage confirm floor, mode
  checked per call). Writes act on exactly one business ("all"
  rejected), cross-business refs fail not_found/validation, secondary
  permissions rechecked (bulk delete needs contacts.delete role+scope).
  Confirm/dry-run previews are handler-computed exact counts inside a
  rolled-back savepoint (zero side effects, invalid payloads fail
  before a token is issued); chatbot pending_confirmation carries the
  same preview. Write idempotency_key replays stored responses
  (`mcp_idempotency_records`, migration 0023; payload mismatch 409);
  bulk tools rate-limited 2/min. Won sets subscription/project
  pending_setup only (records stay explicit finance/project steps).
  Tests: `backend/tests/test_mcp_p2.py` (12: catalog, listing by role,
  disabled hidden+rejected, CRUD/find-or-create/idempotency/dry-run,
  tags/lists/segments, bulk upsert+actions, delete/merge, deal
  lifecycle/won/lost/delete/product snapshot, pipelines/exit reasons,
  permission/scope/isolation, chatbot offered+confirm pause, bulk
  rate limit + audit redaction); P0/P1 count assertions updated to 65.
  Full backend pytest: 255 passed. Migration 0023 up/down/up on
  SQLite. Docs: docs/MCP.md
  status/§1.2/§3 notes+rows/§8, docs/MCP-PROMPTS.md P2 built, BACKEND.md
  MCP P2 section. Next: P3 email/inbox writes (not started); parent
  pushes.
- MCP P1 read-only tools (2027-01-01, backend only, not pushed, no
  migration, no frontend): 43 tools registered in
  `backend/app/mcp_tools_read.py` (thin adapter over existing
  router/service functions; imported by `mcp_registry.py`), registry
  total 45 with the 2 P0 proof tools, zero write tools. Groups:
  reporting 11 (dashboard/funnel/lost-reasons/revenue/finance-analytics/
  email-performance/automation-stats/forecast/activity-digest/
  stuck-deals/daily-briefing), contacts 6, deals 5, email 4, inbox 2,
  automations 5 (incl. validate + simulate), finance 5 (incl. ledger
  import preview), projects 5. All read tier auto, default enabled;
  master switch still defaults OFF. `business_id` = one id or "all"
  (JWT only, API keys bound); cursor pagination limit default 50/max
  200; cross-business id = not_found; secondary domains rechecked by
  role + API-key scope (finance redacts without finance.view in
  dashboard/contact/conversation/projects; digest/calendar filtered;
  mailbox + private-template ownership enforced); minimal PII (bodies/
  notes/address/VAT/billing/external ids stripped, conversation text
  truncated + untrusted_content). Simulate = dry-run in savepoint,
  rolled back; import preview parse/dedupe only; read tools never
  lazy-seed; AI briefing/lost-summary return not_configured + DB facts,
  never invented text. `mcp_service` passes scopes + actor user id in
  ToolContext and maps HTTPException to MCP error codes. Tests:
  `backend/tests/test_mcp_p1.py` (15: catalog, listing/master-off,
  disabled hidden+rejected, permission/scope denial, isolation,
  representative outputs per group, simulate/import zero side effects,
  pagination, chatbot tools_offered); foundation assertions updated to
  45 tools. Full backend pytest: 243 passed. Docs: docs/MCP.md
  status/§1.2/§3 notes/§8, docs/MCP-PROMPTS.md P1 built. Next: P2
  contacts/deals writes (not started); parent pushes.
- MCP P0 backend + chatbot backend (2027-01-01, not pushed, frontend
  separate): one registry (`backend/app/mcp_registry.py`: name/group/
  read-write/scope/tier+floor/default-enabled/schema/handler) powers
  external MCP (`POST /mcp` Streamable HTTP JSON-RPC initialize/
  tools/list/tools/call/ping, stateless, Mcp-Session-Id issued) AND the
  in-CRM chatbot (`POST /api/v1/businesses/{id}/chat` ai.use +
  `/chat/confirm` + GET conversations/messages; OpenRouter tool-calling
  loop on copilot task config, max 5 iterations, confirm/admin-only
  tools pause as pending_confirmation, approve rechecks + resumes,
  reject executes nothing; history in chat_conversations/chat_messages).
  Migration 0022: mcp_settings (master default OFF + external/chatbot
  channel switches), mcp_business_settings (per-business channel
  overrides), mcp_tool_settings (tool/group, global/per-business,
  enabled/tier null=inherit), mcp_call_logs (source mcp_external|
  chatbot, redacted args, latency, error code). Toggle resolution
  master > channel > business-tool > business-group > global-tool >
  global-group > catalog default; admin/system tools default OFF and
  need explicit tool-level enable (group alone never exposes them);
  disabled = unlisted + 403 tool_disabled on both surfaces; tiers
  raised freely, never below floor (API 422, resolution clamps).
  Auth: per-business API keys with `mcp` or `crm:<permission>` scopes
  (bundles read-only/sales/full expand at creation, capped by owner
  role) bound to one business (mismatch 403), or user bearer JWT
  (business_id validated vs membership, cross-business 404); OAuth not
  built (401 WWW-Authenticate -> /.well-known/oauth-protected-resource
  placeholder). Proof tools only: crm_health (system), crm_list_
  businesses (admin), both default off. Admin API owner/admin:
  GET/PATCH /api/v1/mcp/settings, GET/PATCH /api/v1/mcp/tools,
  GET /api/v1/mcp/usage (by tool/user/business/day/source/error,
  success rate, avg/p50/p95, last used, recent redacted logs); every
  call + settings change audited; rate limits reads 120/min writes
  30/min per credential. Design/status: docs/MCP.md §7.8,
  docs/MCP-PROMPTS.md P0/P0.5. Next: parent integrates Settings → MCP
  + chat UI and pushes; then P1 read tools.

- LLM configuration tab (2027-01-01): Settings → LLM (ai.view; manage
  owner/admin) with OpenRouter connection status/test (key never shown),
  cached /models catalog picker (context + pricing/1M, custom id allowed),
  global default model + per-business overrides for 9 tasks (classify,
  reply, summary, personalize, copilot, briefing, lost_reasons,
  automation, campaign_copy) each with fallback model/temperature/
  max_tokens/enabled, resolution business > global > legacy overrides >
  global default > env, fallback tried once on provider/invalid-output
  failure, per-task test runner, monthly budget cap + alert % + usage by
  task/model. Migration 0021 (ai_global_settings + task_configs).
  MCP design: docs/MCP.md (110-tool catalog, admin toggles/usage) +
  docs/MCP-PROMPTS.md (P0–P7 sequential prompts); implementation follows.
- Funnel ends at Won (2027-01-01): lost stages are not funnel segments
  (funnel truncates at first Won); separate Lost counter below the funnel
  shows current lost, lost in period, closed-outcome lost rate
  (lost/(won entered+lost)), lost MRR/one-time value, top exit reasons,
  click opens board filtered to Lost. Backend funnel conversion targets
  next non-lost stage and returns `lost_summary`; per-stage exited_lost
  kept. Verify: specific-business dashboard funnel last segment = Won,
  Lost counter underneath.
- Fresh-start / no auto-seed (2027-01-01): deployment NEVER seeds or
  deletes data — entrypoint = wait DB + migrations only, RUN_SEED removed
  from entrypoint/compose/.env.example, app.seed + sample generation +
  app.remove_sample_data deleted. Manual first run: `python -m
  app.bootstrap` (owner from SEED_OWNER_* + 3 businesses + memberships +
  default pipelines/stages, exit reasons, finance categories; no sample
  records). One-time wipe of existing DB: `python -m app.reset_fresh`
  dry-run counts, `--yes` deletes ALL business data in one transaction
  (child-first FK order, self-refs nulled) keeping users/login,
  businesses, memberships, pipelines/stages, exit reasons, finance
  categories, log settings, sessions. Verify: redeploy (no data change),
  backend console reset dry-run then --yes, refresh -> empty CRM,
  dashboard zeros, pipelines present.
- Professional campaign UI + paced sending (2027-01-01, not pushed):
  wizard Audience -> Content (block editor) -> Schedule -> Review in
  components/Campaigns.tsx; audience builder lists/tags/segments/
  lifecycle/custom filter (incl. custom fields) with live count +
  dedupe/suppression/unsubscribed/already-sent breakdown, exclusions,
  snapshot-at-launch or dynamic-while-sending. Schedule Immediate /
  Scheduled / Paced daily (per-day, start date/time, timezone default
  Europe/Budapest/business, weekdays-only, burst vs spread N hours,
  ramp +N/+% with cap, finish estimate e.g. 20k@1k = 20 sending days).
  Engine: campaign_recipients queue with computed scheduled_for
  (migration 0020 + email_events); worker claims due batches atomically,
  campaign pace AND account daily/warmup caps both apply (lower wins,
  overflow deferred to next eligible day, never exceeded), suppression/
  unsubscribed/bounced rechecked at send time, pause/resume/cancel
  remaining, edit pace recomputes unsent only, idempotent launch/claims/
  stale-claim recovery, progress sent/remaining/next batch/ETA,
  completion notification + Admin Logs failures. List: status chips,
  audience + sent/open/click/bounce/unsub rates, progress, search/
  status/archived filters, duplicate/archive. Detail report: per-day
  sent/opened/clicked, funnel sent->delivered->opened->clicked, top
  links, device/client from open/click events, paginated recipient
  activity. Review checklist identity/audience/pace/subject+preheader/
  spam/link/image/test-sent/DNS + exact launch confirmation modal.
  Verify: Email -> Campaigns -> New campaign, build audience (live
  count), design, Paced 1000/day weekdays-only (finish estimate),
  Review, send test, Launch; Report shows progress/funnel/recipients;
  Pause -> Edit pace -> Resume.
- Email block editor (2027-01-01, not pushed): shared block editor
  (components/EmailBlockEditor.tsx + lib/emailDesign.ts) for campaigns,
  sequence steps, templates, automation send-email/custom-email, lite
  mode for business footer + my signature. Sections 1/2/3 col, heading,
  rich text (contentEditable toolbar, no new dep), image (media
  library upload/URL, alt required), button (Outlook VML), divider,
  spacer, social, product/deal card, HTML block, locked footer;
  drag/duplicate/delete, style settings, conditional tag/lifecycle
  blocks evaluated per recipient at send, variable picker + fallbacks,
  preheader, subject helper, UTM builder, brand kit per business,
  saved blocks, starters (announcement/newsletter/product launch/cold
  plain), raw HTML import + raw mode, preview desktop/mobile/dark,
  send test, link/alt/size/contrast/heading checks, autosave draft +
  capped version history. Backend app/email_design.py compiles design
  JSON to table HTML (inline CSS, responsive, dark meta) + text;
  design_json/preheader stored alongside compiled body_html/body_text
  (migration 0019: + email_media, business_brand_kits,
  email_saved_blocks, email_design_versions), server re-compiles on
  save, sending unchanged. Media: validated/resized/compressed
  (Pillow pinned), uploads volume, HMAC-token public URL
  (PUBLIC_BASE_URL must be public in prod). Verify: Email -> Templates -> New template, add a
  2-col section + button, Preview (mobile/dark), Checks, Save;
  campaign + sequence step + automation custom email open the same
  editor; Footer & signature shows the lite editor.

- Visual automation builder Phase B (2027-01-01, not pushed): grouped
  add-action palette (Email template/custom/enroll-stop sequence, Contact
  tag/list/lifecycle/score/owner/custom, Deal create/move/won/lost/next
  action, Task create/notify, Flow wait/condition/goal-exit/end,
  Integrations webhook/AI); new engine actions send_custom_email,
  mark_deal_won (pipeline Won stage), mark_deal_lost (exit reason/category
  required, DealExit recorded), goal, end. Condition builder AND/OR rows +
  nested groups; fields tags/lists/lifecycle/score/custom/deal stage+value/
  subscription status/email activity+counts/reply classification/product
  owned, evaluated server-side with publish reference checks. Wait fixed
  delay / until date-time / wait-for-event (reply/open/click/tag, optional
  classification/tag filter) with Event/Timeout canvas columns merging
  back; enrollment waiting state in context JSON (_wait + due_at timeout),
  emit_event resumes matching enrollments, process-due runs timeout column;
  steps JSON extension is backward compatible (legacy wait unchanged).
  Goal/exit node conditions checked before every step (and at queue end),
  exits run status goal_met + enrollment completed. Multi-trigger any-of
  start with per-trigger config pickers (tag/form/pipeline stage/
  classification/list/lifecycle); stored as trigger_config.triggers JSON
  (no migration), trigger_type/config columns mirror the first trigger,
  API exposes triggers[] and legacy single-trigger payloads still work;
  emit/scheduled-scan/webhook matching is any-of. Publish validation blocks
  unreachable steps after End, empty branch (both columns), missing
  refs (steps/triggers/conditions), self-trigger loops, empty goal,
  wait without timeout / past until, custom email without subject/body,
  mark-lost without exit reason — node-pinned; drafts still autosave.
  Phase C/D not started. Verify: open Automations, add a second trigger,
  insert Wait -> Wait for event, add steps to Event/Timeout columns, add a
  Goal, break a reference and Publish to see the pinned error.
- Visual automation builder Phase A (2027-01-01): React Flow canvas
  (@xyflow/react 13.1.0 pinned exact + lockfile) replaces the form builder;
  steps JSON remains storage/execution format, lib/automationGraph.ts
  converts steps<->graph losslessly (trigger/gate/steps, branch Yes/No
  columns merging back, "+" insert on every connector, unknown keys kept;
  node --test round-trip suite `npm run test:graph`, also in `npm test`).
  Node cards icon/title/summary/color by type; click-node config drawer with
  real fields (tag/list inline-create, template picker+preview, pipeline/
  stage, wait, condition rows, all other actions; no raw JSON); drag reorder
  within column, delete/duplicate, undo/redo, debounced autosave draft with
  indicator (never auto-publishes; pause-first so invalid edits cannot trap
  a live automation), publish/pause with validation errors pinned to nodes.
  Existing automations and all 7 template clones open in canvas; list/
  templates/runs/enroll/test-run preserved. Backend: POST
  /businesses/{id}/automations/validate structured errors + publish blocked
  on missing business-scoped refs (draft autosave structural-only).
  (Phase B entry above supersedes the original Phase B/C/D note.)
  Verify: open Automations, clone a template,
  insert a branch via "+", break a template reference, Publish shows the
  pinned error; fix it, Publish activates.

- Context/permission-aware navigation + Reports removal (frontend,
  2027-01-01): pure `lib/navigation.ts` is the single nav metadata
  source (group Overview/Sales/Marketing/Operations/Money/System,
  context all|business|both, permission/any-of; ROLE_PERMISSIONS
  mirrors backend/app/permissions.py, roles already on /auth/me so
  backend unchanged). Sidebar, mobile bottom nav (priority-filled),
  More sheet, Cmd+K actions/pages/recents and the NavGuard direct-URL
  state all filter through it. All Businesses shows Dashboard,
  Calendar, Contacts/Inbox/Projects/Finance aggregates and Settings
  (permission permitting, any-membership); Pipeline, Email,
  Automations, Products are business-only and hidden in All (verified
  no aggregate view). Specific-business menus use that membership's
  role (e.g. Finance needs finance.view there). Switching context on a
  hidden page redirects to Dashboard with a notice; direct URL gets a
  friendly select-business/no-permission state; stale remembered
  business falls back to All. Settings: General always (profile,
  2FA/sessions, notifications, businesses); Email + Logs tabs only
  Owner/Admin in All Businesses; per-business sections (team controls
  users.manage, AI ai.view, API api_keys.manage, audit audit.view)
  only in specific-business context. Reports removed entirely:
  /reports redirects to /#insights with notice; Dashboard Insights
  (own period selector, 90d default) holds revenue by business
  (All only)/salesperson/product all-time, full lost-reason breakdown
  (CSV + notes, deals.view) and AI rejection summary; All funnel CSV
  export kept. Matrix documented in FRONTEND.md. Verified: nav matrix
  tests 11 passed (`npm run test:nav`, Node built-in runner — no
  Vitest in frontend), frontend build passed (strict TS; pre-existing
  chunk-size warning only). Not pushed.
- Pipeline funnel visual polish (frontend, 2027-01-01): PipelineFunnel
  rebuilt as one continuous connected funnel — shared boundary widths
  (each segment's top = previous segment's bottom, no gaps/detached
  rectangles), count-proportional (sqrt) widths blended with an ideal
  taper and clamped per-segment drop so 10 -> 0 still tapers smoothly,
  white seams (card colour in dark), subtle vertical gradient, hover
  lift + brightness, rich tooltip. Vibrant palette by position
  (teal -> green -> lime -> amber -> orange -> violet -> blue/pink/
  cyan/indigo); custom non-grey stage colours respected (darkened if
  white text would be unreadable), seeded grey falls back to palette,
  Won = Sellwithmi green, Lost = muted rose + hatch + X. Zero stages
  keep their colour desaturated at reduced opacity (no grey dashed
  bands). White bold stage name + big count inside the segment;
  conversion chip with down arrow on the seam between segments;
  entered/current, conversion, lost, avg days, MRR (+ one-time) in an
  aligned right-hand metrics column on desktop, compact list under the
  funnel on mobile. Header icon, toggle track and totals chips
  polished; dark-mode text/seam overrides added in index.css. Data,
  API, stage click, snapshot/entered toggle and CSV export unchanged;
  frontend only. Verified: frontend build passed (strict TS, no new
  any; pre-existing chunk-size warning only). Not pushed.
- Email settings UX redesign (frontend, 2027-01-01): Settings -> Email
  rebuilt around goals instead of Connection/Identity/Assignments.
  Overview: System email / Campaign senders / Personal inboxes purpose
  cards (count, configured/missing, coverage, health warnings, Add) +
  setup checklist with one-click actions. One Add/Edit wizard
  (components/EmailAccountWizard.tsx + emailShared.tsx): purpose +
  extra roles (system+campaigns blocked plainly) -> provider presets
  (Google/Microsoft 365/SES SMTP/SES API/Custom, auto-filled servers,
  Advanced collapsed, friendly SES regions, SMTP-creds-vs-AWS-keys and
  sandbox notes) -> sender + write-only credentials -> who can use it
  (business chips, campaign eligible/selected people, inbox person,
  defaults; unmodelled existing access kept verbatim) -> test
  connection/send + copyable SPF/DKIM/DMARC. Existing APIs only,
  backend unchanged; save sequence connection->identity->assignments
  with retry reusing created rows; unfinished connections listed under
  "Needs finishing"; accounts grouped by purpose + searchable with
  Edit/Test/Send test/Domain check/Disable/Delete; non-admin read-only
  view kept. Fix found by API smoke test: wizard sends concrete
  host/port/imap_port (explicit nulls crash connection create).
  Verified: frontend build passed (strict TS, no new any); throwaway
  pytest smoke of the exact wizard payloads (SES campaign selected-
  users+default, system with empty assignments, Google inbox, SES API
  keys, PATCH blank-secret retry) 8 passed incl. foundation, then
  removed. Pushed (040164d0).

- Inbox add-to-pipeline backend (2027-01-01): migration 0017
  deals.description (Text nullable; DealIn/DealPatch/serialize_deal +
  deal list/board search, global search and public-API deal search/
  create include it; expected_close_at + line-item recurring_interval
  returned as aliases of expected_close_date/interval). New inbox
  endpoints: GET .../inbox/conversations/{id}/deal-options
  {pipelines+stages, products, owners/members, companies, contact,
  defaults{pipeline_id,stage_id,owner_user_id,company_id,
  contact_business_id,title,description,probability,currency,source}}
  (all options always returned; defaults = default/first pipeline, its
  first stage, current user, contact's or the only company, title from
  contact + cleaned subject); POST .../create-deal (all fields optional:
  title, description, contact_business_id, company_id, pipeline_id,
  stage_id, owner_user_id, currency, probability,
  expected_close_at|expected_close_date, next_action,
  next_action_date|next_action_at, source='inbox',
  line_items[{product_id,name,quantity,unit_price_minor,currency,
  interval|recurring_interval,discount_percent,setup_fee_minor,
  trial_days}], force) -> 201 deal dict + conversation_id, links
  conversation.deal_id, inbox_deal_created timeline + audit; contact
  defaults to conversation/participant match and is find-or-created
  from the participant when contacts.edit; open deal for same
  contact+pipeline -> 409 {detail:{message,existing_deals[{id,title,
  pipeline_id,stage_id,stage_name}]}} unless force. Permissions:
  inbox.view/edit + deals.edit (options deals.view/edit), business
  isolation + mailbox access rechecked (404). POST .../ai-summary
  {mode:full|selected, message_ids} (ai.use + inbox.view/edit) ->
  {summary, structured{summary,who,need,requirements,budget,timeline,
  objections,next_step}, who/need/... top-level, configured,
  fallback_excerpt, message_count, truncated, mode, conversation_id};
  OpenRouter via ai_service.conversation_summary (untrusted-delimited,
  no invented facts, ~24k-char transcript budget, selected ids must
  belong to the conversation); not configured/disabled -> 200
  configured=false, summary=null, fallback excerpt of the chosen
  messages. Tests: backend 150 passed (143 + 7
  test_inbox_add_to_pipeline), migration 0017 up/down/up on SQLite.
  Frontend modal is a separate task.
- Per-business dashboard funnel (2027-01-01): specific-business dashboard
  now leads with a true pipeline funnel hero (components/PipelineFunnel.tsx,
  CSS/SVG tapered stage bands in editable stage colors, width proportional
  to leads with a readable minimum, greyed dashed zero bands, won check /
  lost hatched + X, stage + prominent count, entered/current, conversion
  to next, lost, avg days, MRR + one-time; band click opens board filtered
  pipeline+stage). Pipeline selector lists that business's pipelines,
  defaults to default/first, remembers last choice per business in
  localStorage (`crm-funnel-pipeline:<business_id>`, stale id falls back).
  Current snapshot (hero default) vs Entered in period toggle; period
  picker drives entered/conversion/lost. Empty states: no pipeline
  (create prompt), no stages, zero leads (Add leads -> board new-deal),
  entered-zero switch hint, single-stage note. All Businesses keeps
  collected-revenue KPIs/charts hero with the funnel lower (entered
  default, business + pipeline selectors); specific business drops the
  collected-by-business chart + revenue-share donut, keeps finance KPI
  cards + FinanceAnalytics cashflow graphs below the funnel. Reports
  reuses the standard funnel + CSV. No backend change (funnel API already
  had current/entered/conversion/lost/avg/MRR/one-time/is_won/is_lost/
  color), so backend suite not rerun; frontend build passed, strict TS,
  no new `any`.
- Admin Logs backend (2027-01-01): diagnostic system logs separate from
  AuditLog (migration 0016: system_logs level error|warning|critical,
  source api|worker|email|imap|automation|ai|system, message/exception/
  stack/request/method/path/status/user/business/context JSON, unique
  fingerprint dedupe with occurrence_count + first/last seen;
  system_log_settings singleton capture_warnings default true,
  retention_days 90, max_rows 10000). Central
  system_log_service.log_system_event(db|sessionless, ...) never breaks
  the caller (SAVEPOINT with db, own committed session without, stdout
  fallback, recursion guard) and redacts passwords/tokens/secrets/
  authorization/credentials in message/context/stack. Capture: unhandled
  exceptions (critical, generic 500), HTTP 5xx, failed-login + rate-limit
  warnings, worker stage/job failures (stages isolated), SMTP/SES send +
  connection-test failures, IMAP sync, automation step + outgoing
  webhook failures, AI provider/invalid-output/slow-call, push failures,
  bounce/complaint warnings, DB readiness, startup config warnings.
  API owner/admin of any business only: GET /api/v1/admin/logs
  (page/page_size 10|50|100, level/source/business/date/search/
  include_warnings filters, counts ignoring level/include_warnings,
  settings embedded), GET /{id} detail (stack/context/fingerprint),
  DELETE /{id}, DELETE / (filtered or all), GET/PUT /settings
  (retention 1-3650, max_rows 100-1M). Retention cleanup on list +
  settings PUT (forced), on write + worker (throttled). Deletes/settings
  audited in AuditLog (counts/values only). Tests: backend 143 passed
  (136 + 7 test_admin_logs), migration 0016 up/down/up on SQLite.
  Frontend Admin Logs UI is a separate task.
- Email templates/footer/signature backend (2027-01-01): per-user private
  + shared templates per business (migration 0015: visibility private|shared,
  purpose reply|campaign|general mapped from legacy category, variables;
  existing templates shared), business email footer (one per business,
  logo/address/links/legal) and per user+business signature. Private
  templates invisible + 404 to everyone but creator (incl. owner/admin);
  creator edits/deletes own, owner/admin/manager (settings.edit or
  email.accounts.manage) manages shared + footer; email.edit or
  inbox.send/edit creates templates/own signature. POST email/preview
  (legacy templates/preview kept) renders recipient-accurate subject/html/
  text with contact/custom/business/sender variables, signature then footer
  exactly once (data-crm markers, pasted preview never duplicates),
  campaign unsubscribe placeholder. Shared render_email helper used by
  preview, inbox reply/compose (rendered body stored, scheduled sends match
  preview), campaign/sequence/automation (footer before signed unsubscribe,
  never duplicated; automations shared templates only). Signature
  precedence: user-business row governs if present (disabled/empty = none),
  else identity signature, never both. Tests: backend 136 passed
  (129 + 7 test_email_templates_footer), migration 0015 up/down/up with
  legacy template backfill. Frontend templates/footer UI is a separate task.
- Finance Sheet bulk-save backend (2027-01-01): POST
  /api/v1/finance/ledger/bulk {creates,updates,deletes} with client_id
  correlation, atomic all-or-nothing across businesses (validate
  finance.edit per business, record ownership, automatic-payment
  annotation-only, entry_type immutable, amount>0, HUF/EUR/USD,
  status/recurring/method enums, ISO dates before applying; any error
  = no changes, 403 permission / 422 validation with
  detail {message, errors:[{client_id,field,message}]}), one
  transaction, custom categories create-or-reuse, per-business audit
  summary (counts only), response created/updated ledger rows +
  deleted refs + counts. Single ledger PATCH refactored onto the same
  apply/annotation helpers. Tests: backend 129 passed (125 + 4 bulk:
  mixed create/update/delete + signs, atomic rollback, permission
  isolation, automatic annotation vs core-edit). Frontend Sheet mode
  is a separate task.
- Contacts inline create (2027-01-01): New/Edit contact form can create
  tags, lists and companies inline without leaving the modal
  (components/ContactPickers.tsx: searchable comboboxes, chips,
  Enter/click Create '<name>' creates + selects, company quick-create
  with optional website/domain, role-in-company unchanged, sections
  shown even when empty, errors inline, cache upsert + invalidate).
  Backend create tag/list/company is now idempotent: case-insensitive
  duplicate name (companies also normalized domain/website) within the
  business returns the existing record with 200 instead of 409/duplicate;
  name-vs-domain matching different companies still 409; names trimmed,
  blank 422; contacts.edit + business scoping unchanged. Tests: backend
  125 passed (124 + 1 dedupe/isolation/viewer), frontend build passed.
- Email connections (backend, 2027-01-01): global Connection -> Identity ->
  Assignments (migration 0014, legacy SendingAccount/Mailbox backfilled
  idempotently, encrypted passwords copied as-is). Owner/admin-only
  /api/v1/email-connections CRUD + identities/assignments/DNS-check/
  test-connection/test-send, GET /api/v1/email-identities/available,
  SES SMTP (host auto-fill) + SES API (stdlib SigV4, no boto3) + IMAP on
  the connection, Fernet write-only secrets, host SSRF validation,
  per-business SendingAccount + per-user Mailbox shadows keep the Phase
  7/8 engine working; system identity for password reset/invites with
  env-SMTP fallback, hard-blocked for campaigns; campaign/sequence/inbox
  assignment enforcement + default-identity routing; SES/SNS bounce/
  complaint webhook (real SNS signature validation) -> per-business
  suppression. Admin scope: assignments/businesses/users limited to
  businesses the admin admins; identities assigned elsewhere are locked.
  Legacy inbox assignments are business-wide (is_legacy) until an admin
  saves dedicated per-user assignments. Tests: backend 124 passed
  (103 + 21 test_email_connections), migration 0014 up/down/up on SQLite
  with legacy rows. Frontend Email/SMTP settings UI is a separate task.
  Finance ledger frontend is DONE and pushed (commit e9049acb).
- Finance ledger upgrade (backend, 2027-01-01): unified Excel-style ledger
  over Payment+Expense (migration 0013: payment category/account/
  counterparty/recurring, expense title/status/due_date/paid_at/account/
  method, managed finance_categories lazy-seeded defaults per business,
  backfill subscription->Subscriptions/invoice->Services). APIs:
  GET/POST/PATCH/DELETE businesses/{id}/finance/ledger[/{type}/{id}],
  GET /finance/ledger (all authorized), categories CRUD per business +
  GET /finance/categories, CSV/XLSX import preview+import per business and
  all-business (Hungarian amounts/dates, Fizetett, dedupe, formula cells
  rejected; openpyxl==3.1.5). Paid expenses only in profit; pending/
  overdue/pending-income separate; automatic payments annotation-only.
  Dashboard finance_series/by_category/by_business/by_account added.
  Tests: backend 103 passed (93 + 10 test_finance_ledger), migration
  0013 up/down/up + backfill on SQLite, seed x2 idempotent, sample
  removal keeps categories. Frontend ledger UI done + pushed (e9049acb).
- Phase: 14 complete (2027-01-01) — ALL PHASES 0-14 DONE. Hardening/
  deployment/launch: prod config fail-fast, security headers/request IDs/
  logging, failed-login rate limiting, TOTP 2FA + sessions, /health/ready,
  worker graceful shutdown, pinned deps, pip-audit (1 transitive Pillow
  CVE no fix, unused path), secrets scan clean; Docker: nginx frontend
  proxying /api to backend, non-root backend entrypoint migrations+seed,
  healthchecks, prod compose + Caddy auto-HTTPS; backup/e2e-smoke/
  remove-sample-data scripts; DEPLOYMENT.md + LAUNCH-CHECKLIST.md.
  Migration 0012 (users totp fields, refresh_tokens device metadata).
  Tests: backend 93 passed, frontend build passed, migration up/down/up,
  E2E smoke ALL PASS (SQLite), sample removal 57->0 rows.
  Docker/Postgres confirmed working: Geráld ran the final pack in
  Docker Desktop on Windows (2027-01-01) — running fine.
  Repo: github.com/mmaaz152002-dotcom/sellwithmi-crm (initial push
  2027-01-01). PWA icons + docs/ui mockups are binary and not in git;
  regenerate icons with scripts/generate_icons.py after cloning.
  Easypanel: docker-compose.easypanel.yml (no Caddy/host ports/Mailpit/
  MinIO; domain -> frontend:5173; icons generated in frontend build).
  Next: Easypanel deploy, OpenRouter key / email / Fluent import.
- Last completed (Phase 13): PWA manifest SellWithMI CRM + generated
  192/512/maskable icons + hand-written service worker (app-shell cache,
  offline fallback, /api + /health network-only never cached, push +
  notification-click deep links), install prompt + update toast
  (lib/pwa.ts). Push: VAPID env (VAPID_PUBLIC_KEY/PRIVATE_KEY/SUBJECT,
  backend/generate_vapid.py), subscriptions per user/device, pywebpush
  sender injectable/fake in tests + graceful unconfigured, preferences
  replies/tasks_due/payment_failed/trial_ending/mentions (email_digest
  stored only, sender later), central notification_service (membership
  recheck, dedupe_key, category suppression, deep link_url) now used by
  inbox/projects/automations; payment-failed + worker trial-ending scan
  wired; bell mark-all-read + click deep link. Global search Cmd+K:
  GET /api/v1/search permission-scoped grouped (contacts/companies/deals/
  projects/tasks/conversations/products/invoices), keyboard nav, recents,
  quick actions, business switch. Calendar GET /api/v1/calendar (tasks,
  bookings, deal next actions/close, trials/renewals, scheduled email;
  NO Google sync yet) month/list page. Booking pages per business/user
  (booking.manage owner/admin/manager/sales): slug/duration/buffer/
  timezone/availability, public /book/:slug slots + book creates
  contact (that business only) + deal (stage history) + task +
  notification + automation event, overlap double-book 409 (app-level
  check, no DB exclusion constraint yet), honeypot + rate limit,
  /book/manage/:token cancel/reschedule. Fluent migration: contacts
  import preset=fluentcrm auto-detect (Name split, Status normalize,
  Tags/Lists, external_source=fluentcrm) + POST projects/import/
  fluentboards (board->project, stage->stage, done stages completed,
  dedupe re-import); wizard preset buttons in Contacts/Projects.
  Polish: lazy routes (chunk warning gone; Dashboard/Recharts 456 kB
  largest), skeletons, dark mode tokens, mobile nav Dashboard/Inbox/
  Pipeline/Projects/More, focus rings + aria labels, error boundary,
  real 404, Hungarian accents verified in tests/UI.
- Tests (Phase 13): backend pytest 87 passed (81 prior + 6 new: search
  scoping, push sub/prefs/fake send, booking double-book/reschedule/
  cancel, calendar aggregation, FluentCRM preset, FluentBoards preset);
  frontend build passed; dist manifest.webmanifest/sw.js/offline.html/
  icons verified present; migration 0011 upgrade->downgrade 0010->upgrade
  SQLite OK; seed x2 idempotent; live smoke health phase 0-13, login,
  search, calendar kinds, prefs unconfigured, booking page/slots/book
  Ágnes Nagy/cancel, notification deep links.
- Last completed (Phase 12): API keys per business (shown once, SHA-256
  hash + prefix stored, scopes contacts/companies/deals read/write +
  events:write + finance:read, expiry, IP allowlist CIDR, per-key rate
  limit, usage/last-used, revoke/rotate immediate, audit log; Bearer or
  X-API-Key; key determines business so cross-business is impossible).
  Public API /api/public/v1: contacts CRUD/upsert/bulk-upsert (500 max,
  per-row results, external_id/email match, tag/list names, company
  resolve/create, conflict last_write|skip_older), tags/lists attach/
  detach, companies CRUD/upsert, deals create/get/list/move (lost requires
  exit reason), events/track (timeline + custom_event automation trigger
  with event_name config), subscriptions read (finance:read), sync pull
  updated_since + cursor pagination, tombstones endpoint, Idempotency-Key
  stored-response replay (409 on payload mismatch), consistent errors,
  OpenAPI tag public-api. Outgoing webhooks per business (events
  contact.created/updated/deleted, deal.stage_changed/won/lost,
  payment.succeeded/failed, reply.received, form.submitted, * wildcard;
  secret shown once Fernet-encrypted, HMAC-SHA256 X-CRM-Signature over
  timestamp.body, delivery log, worker retry backoff 1m/5m/30m/2h/12h max
  5 attempts, test ping, manual retry, SSRF guard reused, auto-disable
  after 10 consecutive failures; internal events mirrored via emit_event).
  Management API + Settings UI (components/ApiSettings.tsx: keys/scopes/
  IP/rate, copy-once secret banner, revoke/rotate, webhooks/events/test/
  pause/rotate-secret/delete, delivery log + retry, usage counts, curl
  examples, OpenAPI link note). Permissions api_keys.manage (owner/admin).
- Tests (Phase 12): backend pytest 81 passed (75 prior + 6 new: key hash
  not exposed + scope denial + isolation, bulk upsert 50 idempotent +
  skip_older + updated_since/cursor + tombstone, companies/tags/lists,
  deal create/move lost-reason + event automation, webhook signature/
  retry/test/SSRF, rate limit/IP allowlist/expiry/revoke/rotate/usage);
  frontend build passed (chunk warning only); migration 0010
  upgrade->downgrade 0009->upgrade SQLite OK; seed x2 idempotent; live
  uvicorn smoke health phase 0-12 + key create + bulk sync 50 twice
  (created 50 then updated 50, no duplicates) + trial_started event.
- Last completed (Phase 11): OpenRouter client backend-only (key from
  OPENROUTER_API_KEY env, never returned/logged/frontend; per-task models
  AI_MODEL_* default openai/gpt-4o-mini + per-business overrides; injectable
  transport for tests; timeout/retry/backoff; structured JSON Pydantic
  validation + one repair retry; usage/cost log without prompt/secrets;
  per-business monthly budget cap micro-USD + rate limit; prompt-injection
  guardrails — untrusted email/contact data delimited, AI suggestions only,
  no direct actions/auto-send). Features: inbound auto-classify (heuristic
  fallback, manual override wins, unsubscribe suppresses, automation event
  carries classification), suggested reply draft, cold-email personalization,
  rejection summary from Phase 6 ai_payload validated against DB
  counts/percents + cache, contact summary/next action, daily briefing,
  copilot over predefined permission-scoped data tools (no raw SQL, finance
  only finance.view), automation AI step classify/summarize/draft logged,
  per-business AI settings (enabled/budget/models/auto-classify/suggested).
  Permissions ai.view/use/manage. Frontend components/Ai.tsx: dashboard
  briefing + rejection cards, Reports rejection, inbox AI panel
  (classify/confidence/tone/insert/regenerate), contact AI summary, email
  personalization box, Shell copilot drawer, Settings AI section; clear
  not-configured states, no fake AI output.
- Tests (Phase 11): backend pytest 75 passed (68 prior + 7 new: not-configured
  graceful, inbound auto-classify + suggested reply + prompt injection
  executes nothing, personalize repair retry + usage log no secrets,
  rejection numbers validation/cache, contact summary/briefing/automation
  AI step, budget cap + isolation, copilot finance scoping + viewer denied;
  fake transport, no real key/network); frontend npm run build passed
  (chunk warning only); migration 0009 upgrade->downgrade 0008->upgrade on
  SQLite OK; seed twice idempotent; live uvicorn smoke health phase 0-11 +
  login passed.
- Last completed (Phase 10): projects per business (contact/company/deal/
  subscription links, status planned/active/on_hold/done/archived,
  owner/members, budget hours/amount, hourly/cost rates, color) with
  templates seeded per business (Khutbif Mosque Onboarding, Sellwithmi
  Store Setup, Agency Website Project; stages + task templates with due
  offsets/checklists), instantiate + create-from-won-deal (duplicate 409);
  board stages add/rename/reorder/delete-with-move (done stage completes);
  tasks standalone or in project (contact/deal/conversation links),
  assignees, priority, due/start, estimate, labels, validated custom-field
  JSON, checklist/subtasks, blocked_by dependencies with cycle check,
  recurring daily/weekly/monthly spawning next on complete (idempotent),
  comments with @mention notifications, attachments local upload
  (allowlist + sniffing + size cap, UPLOAD_DATA_DIR/UPLOAD_MAX_BYTES,
  permission-checked download; S3/MinIO later); time tracking one running
  timer per user + manual entries + billable/rate snapshots + timesheet
  per project/user/contact; profitability collected linked revenue - time
  cost - linked expenses (money redacted without finance.view incl. board);
  My Tasks + calendar endpoints, overdue scan notifications (worker +
  manual), automation create_next_action + inbox next-action now create
  real tasks, dashboard task KPIs/widget live. Frontend /projects (cards
  progress/budget/due, board drag-drop + list, calendar month grid, My
  Tasks, templates, task drawer checklist/subtasks/comments/timer/time/
  attachments/dependencies/recurring, running-timer pill), create-from-deal
  button on deal drawer, contact Projects tab real, dashboard Tasks widget.
  Seed: templates all businesses + labeled sample Al-Noor onboarding
  project (5 tasks) + standalone sample task.
- Tests (Phase 10): backend pytest 68 passed (61 prior + 7 new: template
  instantiate/from-deal, stage delete/move + task CRUD/subtask/checklist/
  mention, dependency cycle + recurring, timer one-running + manual +
  profitability math + timesheet, attachment upload/download/rejections,
  automation+inbox real tasks + dashboard live, overdue scan + isolation/
  permissions + calendar; Phase 6 tasks_due assertion updated to live 0);
  frontend npm run build passed (chunk warning only); migration 0008
  upgrade->downgrade 0007->upgrade on SQLite OK; seed twice idempotent;
  live uvicorn smoke health phase 0-10, login, /projects sample project
  5 tasks, /my-tasks 6 tasks.
- Last completed: IMAP mailboxes per business (Fernet-encrypted password,
  never returned, linked sending account, folder, create-contacts setting,
  UID-cursor sync via worker poll + manual Sync now, injectable client);
  signed inbound webhook (EMAIL_WEBHOOK_SECRET) as provider alternative;
  one inbound pipeline (RFC822/webhook parse, Message-ID dedupe, threading
  by In-Reply-To/References then normalized subject+contact, contact match
  or optional create, campaign/sequence send match by headers then
  sender+account, deal auto-link, timeline events); heuristic classification
  interested/question/not_interested/auto_reply/other/needs_review (manual
  override; ai_classification/ai_confidence/suggested_reply fields reserved
  Phase 11); genuine replies mark EmailSend replied_at/reply_count (email
  analytics replied now real), stop sequence enrollments (stop_on_reply),
  notify inbox members/assignee; OOO/auto-reply does not count or stop;
  removal requests suppress as unsubscribe. Conversations API: list filters
  (unread/needs-reply/classification/assigned/mine/search, per-business +
  all-businesses aggregate), detail thread (sanitized HTML, attachments
  metadata), assign/snooze/archive/star/labels/read-unread, internal notes,
  reply/forward/compose via Phase 7 sending accounts with In-Reply-To/
  References headers, templates, scheduled send (worker), suppression
  rechecked at send; one-click actions (move/create deal, next action/task,
  add tag/list, start/stop sequence, mark won/lost with exit reason,
  suppress/unsubscribe) rechecking underlying permissions; notifications
  table + unread-count API. Permissions inbox.view/edit/send
  (owner/admin/manager/sales), mailbox manage = email.accounts.manage.
  Frontend /inbox 3-pane matching mockup 04 (thread list filters/badges,
  thread view sandboxed-iframe HTML, right contact/deal/finance/AI-actions
  panel labeled "AI in Phase 11", reply composer, mailbox settings modal,
  compose modal, nav unread badge + notifications bell, mobile list->thread);
  contact profile Send email opens compose. Seed: inactive sample mailbox +
  3 labeled sample conversations (Ahmed interested, Yusuf question, Sara
  not-interested) linked to sample contacts/deals.
- Tests: backend pytest 51 passed (41 prior + 10 Phase 8: mailbox password
  encryption, raw parse/thread/sanitize, reply stops sequence + analytics +
  dedupe, OOO heuristic, removal suppresses, webhook secret + isolation +
  all-businesses, reply threading headers + compose, one-click tag/next
  action/move/lost/suppress, fake-IMAP sync + dedupe + contact creation,
  viewer denial + notifications); frontend `npm run build` passed
  (chunk-size warning only); migration 0006 upgrade->downgrade 0005->upgrade
  on SQLite OK; seed twice idempotent + live uvicorn smoke (health phase
  0-8, login, all-businesses inbox 3 sample threads unread=3) passed.
- Phase 9 done: automations engine (backend/app/automation_service.py +
  routers/automations.py, migration 0007). Automations per business
  (trigger+config, AND/OR conditions, validated ordered steps JSON,
  draft/active/paused, re-entry once/always/cooldown, stats) with
  enrollment/run/step logs, event dedupe (unique automation+event_key),
  wait delays via due_at (worker + manual process-due), scheduled scans
  (trial ending/renewal due/invoice overdue/no reply, deduped), manual
  enroll + dry-run test (would-do logs, no side effects), signed webhook
  trigger (per-automation secret hash, shown once). Triggers wired via
  emit_event: contact created, form submitted, tag/list added, lifecycle
  changed, deal created/stage changed/won/lost, reply received +
  classification, email opened/clicked/bounced/unsubscribed, payment
  succeeded/failed. Actions: tag/list add-remove, lifecycle/score/owner/
  custom field, create/move deal (lost requires exit reason), next-action
  placeholder (deal next action + activity + notification; Phase 10 tasks
  later), send email template (queued automation_email job, suppression +
  caps rechecked), enroll/stop sequence, notify, wait, if/else branch,
  signed webhook POST out with SSRF guard (private IPs/localhost blocked
  unless AUTOMATION_ALLOW_PRIVATE_WEBHOOKS dev env), AI step reserved
  Phase 11 no-op logged. Loop protection: max 50 steps, event depth 3;
  action retry once then failed run/step log. Permissions
  automations.view (owner/admin/manager/sales) / automations.edit
  (owner/admin/manager). Frontend /automations: list + stats + toggle,
  builder (trigger/config, condition rows, step add/reorder/remove with
  per-action fields, branch JSON), template gallery clone (7 seeded draft
  templates in Khutbif, none active), run history with step logs,
  test/enroll panel, process-due/run-scans buttons; contact profile
  manual enroll + dry-run.
- Tests: backend pytest 61 passed (51 prior + 10 Phase 9: CRUD/validation/
  template clone, tag trigger + conditions, reply classification moves
  deal, payment-failed trigger + trial scan dedupe, wait delay +
  process-due, branch + dry-run no side effects, re-entry once + webhook
  trigger dedupe/secret, webhook-out SSRF block + signed fake payload,
  send-email action queue + loop protection, isolation + viewer denied);
  frontend build passed (chunk warning only); migration 0007
  upgrade->downgrade 0006->upgrade OK; seed twice idempotent (7 draft
  templates, 0 active) + health phase 0-9 smoke passed.
- In progress: —
- Next step: preview + final pack + Geráld Docker run. AI needs
  Geráld's OPENROUTER_API_KEY in backend .env to go live (never
  chat/frontend); until then not-configured states + heuristic fallback.
  API keys/webhook secrets are created in Settings per business (shown
  once); production webhook receivers must verify X-CRM-Signature.
- Known limitations / blockers: no real IMAP/SMTP credentials or outreach
  domains yet — Geráld must provide mailbox + sending accounts, SPF/DKIM/
  DMARC, EMAIL_CREDENTIAL_ENCRYPTION_KEY, EMAIL_WEBHOOK_SECRET,
  PUBLIC_BASE_URL for production; IMAP is polling (no IDLE), inbox
  attachments metadata-only (task attachments stored locally, S3/MinIO
  later; deleted attachment files not yet cleaned from disk),
  AI not live until OPENROUTER_API_KEY set (heuristic fallback); Resend adapter not built (SMTP/IMAP + SES SMTP/API done);
  queue/sync/webhook-retry DB-polled + API rate limit in-memory per process (Redis/ARQ later); Docker/Postgres still untested in
  build env (SQLite tested); Stripe/Hungarian invoicing later; drag-drop
  HTML5 mouse-only; form rate limit in-memory.
- How to verify current state: see README; seed, log in, open Projects
  (sample Al-Noor onboarding), open board, drag a task, open task drawer,
  start/stop timer, check My Tasks + Calendar + Templates; dashboard Tasks
  widget shows live counts.

## Decisions

<!-- Date — decision — reason. Append, don't rewrite history. -->
- Stack locked as above; Vite (not Next.js) because FastAPI is the backend
  and this is an internal app (no SSR/SEO need).
- OpenRouter for all LLM features, backend-only, model configurable per task.
- Per-business API keys/endpoints for contact sync (external_id upserts).
- Design follows approved mockups + Sellwithmi colors; tokens in `FRONTEND.md`.
- 2027-01-01 — JWT access + rotating refresh in httpOnly cookies; CSRF header guard.
- 2027-01-01 — SQLite fallback for local dev/tests; Postgres Docker/prod default.
- 2027-01-01 — First-owner registration only; teammates join by invite.
- 2027-01-01 — Phase 3: companies are per-business; person global, relationship per business.
- 2027-01-01 — Export routes are /contacts-export (avoid clash with /contacts/{id}).
- 2027-01-01 — Phase 4: exit stage = stage exited from; exit reasons customizable
  per business (seeded defaults, lazy-seeded for new businesses); deal delete is
  soft-delete via exit flow requiring a reason.
- 2027-01-01 — Email connections: global connection/identity/assignment
  model with per-business/per-user shadow SendingAccount/Mailbox rows so
  the existing engine is unchanged; SES API via stdlib SigV4 (no boto3);
  legacy inbox access stays business-wide until dedicated assignments are
  saved; system identity never sends campaigns.
- 2027-01-01 — Admin Logs: system_logs is diagnostics only (deduped,
  retention-pruned, deletable, owner/admin of any business sees all);
  AuditLog stays the who-did-what record. Log user/business ids are
  plain strings (no FK) so logs survive deletions and sessionless
  failure writes; date filters use last_seen_at; counts ignore
  level/include_warnings so level tabs stay stable.
- 2027-01-01 — Email templates/footer: private templates are creator-only
  even against owner/admin; signature precedence user-business row (if
  present) over identity signature, never both; one shared render helper
  for preview + inbox + campaign/sequence/automation so preview matches
  sent; footer/signature appends are marker-idempotent; campaign preview
  shows an unsubscribe placeholder that is replaced by the signed link at
  send; system/test mail excluded from business footer.
- 2027-01-01 — Finance ledger: manual/imported entries live in Payment/
  Expense rows (source ledger_manual/ledger_import), never a parallel
  table, so reports reconcile; categories are managed per business but
  entries keep text category (delete/rename never rewrites entries);
  ledger currencies restricted to HUF/EUR/USD; month-only import dates
  land on the 1st; blank Paid column = pending.
- 2027-01-01 — Phase 5: payments are collected-revenue truth (succeeded minus
  refund rows); invoice amount_paid cached from payments; multi-currency grouped
  by currency (no fake FX) until exchange-rate snapshots exist; renewal invoices
  idempotent via unique (business, subscription, period_start); won-deal finance
  conversion is explicit (finance.edit), not automatic on stage move.
- 2027-01-01 — Phase 6: funnel entered/conversion are cohort-based on immutable
  stage history (conversion = entering immediate next stage); avg days mixes
  completed + current stays; dashboard finance figures redacted without
  finance.view; marketing/tasks metrics are null until their phases.
- 2027-01-01 — Phase 7: SMTP-first provider-agnostic email engine (SES/Resend
  adapters later behind same sender callable); DB-backed job queue instead of
  Redis/ARQ transport for now (dedupe keys keep handlers idempotent);
  sending-account passwords Fernet-encrypted, never API-returned; suppression
  enforced at audience + send time; campaigns subscribed-only, sequences
  exclude customers by default; signed tracking/unsubscribe tokens.
- 2027-01-01 — Phase 10: task attachments on local disk (UPLOAD_DATA_DIR,
  allowlist+sniffing+size cap) until S3/MinIO adapter; profitability from
  collected payments linked via deal/subscription/invoices minus time cost
  minus expenses.project_id, redacted without finance.view; one running
  timer per user globally; recurring spawn idempotent by parent+due date.
- 2027-01-01 — Phase 9: automations run in-process via emit_event hooks +
  DB-polled worker (waits/scans); runs deduped by event key; dry-run logs
  would-do steps only; webhook-out SSRF-guarded + HMAC-signed; AI step is
  a logged no-op until Phase 11; next-action action uses deal next action
  + notification until Phase 10 task table exists.
- 2027-01-01 — Phase 8: IMAP polling + signed inbound webhook share one
  reply pipeline; Message-ID dedupe; genuine replies stop sequences and mark
  sends replied, auto-reply/OOO does neither; heuristic classification until
  Phase 11 AI fields are filled by OpenRouter; attachments metadata-only.

- 2027-01-01 — 20k scalability hardening (migration 0018, local only,
  not pushed; Phase B also still pending push approval): clean
  pagination contract `{items,total,page,page_size}` (25/50/100) for
  contacts/companies/deals/inbox (+ per-stage board pages with
  load-more), bulk select-page + select-all-matching filter payload,
  N+1-free batch serializers, SQL segment/audience filters, 34
  composite indexes + Postgres pg_trgm trigram search indexes
  (SQLite LIKE fallback), background chunked CSV import with
  progress + error report (no row cap, 50 MB file cap), streaming
  export, column-row dashboard/funnel aggregates (no cache needed
  yet). Details in BACKEND.md/FRONTEND.md "Scalability hardening".
  Load test `scripts/load_test.py`, full seed (20k contacts across
  3 businesses, 5k deals, 50k sends, 50k conversations, 100k timeline
  events, bulk inserts, seed 35s) on SQLite — no Postgres available
  locally, so search numbers are LIKE-scan pessimistic vs pg_trgm:
  contacts page p95 33ms, page 40 45ms, search email 134ms, name
  113ms, tag+lifecycle filter 21ms, all-businesses contacts 146ms,
  companies 12ms, deals list 34ms, board 295ms, inbox business
  101ms / all 265ms, unread 104ms, dashboard business 372ms,
  dashboard all-businesses 592ms (only endpoint over ~500ms p95;
  was 2713ms before fixes), funnel 386ms (was 1055ms), global
  search 40ms, campaign audience-count 42ms, automation burst
  90ms/event p95 (100 events). Verified: full pytest 170 passed,
  frontend `npm run build` OK, migration 0018 SQLite
  upgrade/downgrade/upgrade OK; Postgres trigram path untested
  (no local Postgres). Pickers still show first 100 contacts/
  companies (searchable server pickers = follow-up).

- 2027-01-01 — Contacts bulk operations upgrade (local only, not pushed;
  Phase B + scalability also still pending push): selection checkboxes in
  a single business AND All Businesses (page select, shift-click range,
  select-all-matching filter, clear, sticky bulk bar with count +
  per-business breakdown), grouped Organize/Engage/Danger menus —
  add/remove tags & lists with inline-create picker, lifecycle, email
  status/consent guardrails, assign owner, add to pipeline (skip
  existing open deal option), enroll automation, enroll/stop sequence,
  export selected/filtered, soft delete with type-the-count confirm for
  select-all-matching or >50. Backend: one bulk core behind
  per-business (strict) and all-businesses (grouped per business,
  per-business permissions, partial succeeded/skipped/failed report with
  reasons) endpoints, `{filter, action, params}` + `params_by_business`,
  idempotent tag/list, audit counts per business, automation events only
  emitted when a trigger actually listens (no flooding). Details in
  BACKEND.md/FRONTEND.md "Contacts bulk operations".

## Definition of done (every task)

- [ ] Scope complete, existing functionality preserved, no duplicate logic
- [ ] Business isolation + permissions enforced and tested where relevant
- [ ] Loading/empty/error/success states handled (frontend); secure errors (backend)
- [ ] Tests/lint/type checks/build actually run; results reported
- [ ] `AGENTS.md` status updated; `BACKEND.md`/`FRONTEND.md` updated if rules changed
- [ ] Limitations, assumptions, and next step stated clearly

- 2027-01-02 — Omni inbox + AI segmentation (migration 0028): shared
  mailbox per business+identity assigned to many users, many mailboxes
  per user, color/badge segregation + mailbox/business/category filters,
  per-user read state, assignee/internal notes, reply-from receiving
  mailbox; categories customer_lead/support/billing/newsletter/
  notification/spam_like via rules first + classify LLM when uncertain,
  correction sender rules, notify filtering, newsletter auto-archive,
  backfill with cost guard. MCP conversation search category/view/mailbox.
- 2027-01-02 — Compact UX + star important (migration 0029): compact
  density default (32px shared buttons, tighter cards/rows/headers),
  Comfortable toggle, collapsible icon sidebar, collapsible sections
  (settings/dashboard Insights/contact details/inbox filters), all
  persisted per user (lib/uiPrefs); per-user star on shared mailboxes
  (list + header toggle, Starred view + count, bulk star, S shortcut,
  search-combinable), auto-star category/sender rules in Segmentation
  settings applied to new + existing mail, MCP starred filter.
- 2027-01-02 — Modal backdrop fix app-wide: root cause was `.page-enter`
  retaining a transform, trapping `fixed inset-0` backdrops inside the
  content column (partial gray blocks, sidebar/header undimmed). All
  modals/drawers/confirms/palette/copilot/full-screen workspaces now use
  shared `components/Modal.tsx` (portal to body, charcoal/50+blur
  full-viewport backdrop, scroll lock, Esc/backdrop topmost-only, focus
  trap/restore, sticky header/footer); ~14 duplicated local Modal
  implementations deleted; toasts/bulk bars portalled; page-enter fill
  changed to backwards. Regression: `frontend/scripts/overlay.test.mjs`.
