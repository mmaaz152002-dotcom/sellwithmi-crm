# Sequential Coding Agent Prompts
## Multi-Business Agency CRM + Project Management

**How to use:**
1. Put `AGENTS.md`, `BACKEND.md`, `FRONTEND.md` in the repo root, the 4 UI mockup
   images in `docs/ui/`, and the feature spec in `docs/`. Color tokens are already
   inside `FRONTEND.md` (full table also in `color-theme.md`).
2. Paste **Prompt 0** first. Then paste one prompt at a time, review/test the
   result, commit to Git, and only then move to the next prompt.
3. Do not paste all prompts at once.

**Feature coverage (nothing missed):**
- Multi-business + global/per-business dashboards → Prompts 1, 2, 6
- User roles/permissions, audit log → Prompt 2
- Contacts/companies, tags, lists, custom fields, segments, lead scoring,
  lead-capture forms, CSV import/export, duplicate merge, GDPR → Prompt 3
- Products/plans, multiple pipelines per business, add/delete/reorder stages,
  deals Kanban, line items/prices, stage history, exit/rejection reasons → Prompt 4
- Subscriptions, invoices, payments, expenses, contact finance, MRR/LTV,
  revenue per contact/business/product/salesperson → Prompt 5
- Funnel chart (count/conversion/lost/avg-days/MRR per stage), forecast,
  lost-reason analysis panel → Prompt 6
- Email inside the app: sending accounts/domains, campaigns, cold sequences,
  suppression, A/B tests, analytics → Prompt 7; unified inbox + reply sync → Prompt 8
- Automations (visual builder + templates) → Prompt 9
- Projects/tasks, templates, time tracking, profitability → Prompt 10
- AI via OpenRouter: reply classification, suggested replies, personalization,
  rejection-reason AI summary, contact summary, daily briefing, copilot → Prompt 11
- Per-business API keys/endpoints, contact sync/upsert, webhooks → Prompt 12
- PWA, push notifications, Cmd+K search, calendar/booking, Fluent migration → Prompt 13
- Security hardening, deployment, backups, E2E tests → Prompt 14
- Phase 2 extras: WhatsApp/omnichannel, client portal, Gantt, Hungarian
  invoicing (Szamlazz.hu/Billingo), MCP server → Prompt 15 (optional, after launch)

**Locked stack:**
- Backend: Python + FastAPI, SQLAlchemy 2, Alembic, Pydantic
- Frontend: React + TypeScript (`.tsx`) + Vite, Tailwind CSS, shadcn/ui-style components, TanStack Query, React Router, dnd-kit, Recharts (or ECharts for funnel)
- Database: PostgreSQL
- Queue/cache: Redis + ARQ or Celery (email sending, IMAP sync, automations, AI jobs)
- Files: S3-compatible object storage (MinIO locally)
- AI: OpenRouter, called only from the backend
- PWA: vite-plugin-pwa
- Local/dev: Docker Compose (frontend, backend, worker, Postgres, Redis, MinIO, Mailpit)
- Tests: pytest (backend), Vitest (frontend), Playwright (critical flows)

**Instruction files (always):**
- `AGENTS.md` — overall project instructions/status; read first, update every phase.
- `BACKEND.md` — all backend + security rules; required reading/update for any backend task.
- `FRONTEND.md` — all frontend/design rules; required reading/update for any frontend task.
- Tasks touching both must read and update **both** `BACKEND.md` and `FRONTEND.md` (plus `AGENTS.md`).

**Design system (from sellwithmi.hu):**
- Charcoal `#2E2E2E`, green `#00B14F`, off-white `#F7F7F7`, white cards, pale mint `#E3FAF5`
- Rounded cards ~20px, pill buttons/tags, bold modern sans-serif, flat colors, no gradients
- Match the 4 UI reference images: agency dashboard, pipeline Kanban, contact finance, cold-email inbox

---

## Prompt 0 — Master Context (paste first, once)

```text
You are building a multi-business agency CRM + project management system for my agency.
Businesses: Khutbif AI, Sellwithmi, Agency Services, and more added later without code changes.
It replaces FluentCRM + FluentBoards and adds: multi-business separation, deal/product
revenue, recurring revenue, per-contact finance, cold-email management inside the app,
unified inbox, automations, AI via OpenRouter, per-business API contact sync, user roles,
and PWA.

STACK (locked, do not change without asking):
- Backend: FastAPI + SQLAlchemy 2 + Alembic + Pydantic, PostgreSQL
- Frontend: React + TypeScript (.tsx) + Vite + Tailwind, TanStack Query, React Router, dnd-kit
- Redis + ARQ/Celery worker for email, IMAP sync, automations, AI jobs
- S3-compatible storage (MinIO locally), Docker Compose for local dev
- AI: OpenRouter API, backend only. The API key must never reach the frontend.
- PWA via vite-plugin-pwa

DESIGN: Match the reference UI images I provided. Charcoal #2E2E2E sidebar/headings,
green #00B14F accent, off-white #F7F7F7 background, white cards, pale mint #E3FAF5
highlights, ~20px rounded cards, pill buttons, bold sans-serif, flat colors, no gradients.

NON-NEGOTIABLE RULES:
1. Every business-owned table has business_id. Every query is business-scoped.
   A user/API key for one business must never read another business's data.
   Write isolation tests for this.
2. Money is stored as integer minor units + currency code. Never floats for money.
3. Deals, contacts and project tasks are separate entities:
   Contact/Company -> Deal (sales Kanban, has product line items) -> Won ->
   Project/Tasks + Subscription/Invoice -> Payments -> Revenue reports.
4. Soft-delete important records (contacts, deals). Hard delete only where I say so.
5. Every deal stage change writes an immutable stage-history record (from, to, who,
   when, reason). Funnel reports are built from this history, not from current state only.
6. All secrets in environment variables. Provide .env.example. Never commit real keys.
7. Every phase: Alembic migration, backend tests, frontend builds, and update
   AGENTS.md and docs/PROGRESS.md with what was done, how to test it, and known limitations.
8. Work in small, reviewable steps. At the end of each prompt, STOP, summarize what
   you built, list test results, and wait for my next prompt. Do not start the next phase.
9. Do not invent features outside the current prompt. If something is ambiguous,
   choose the simplest sensible option, note it in docs/DECISIONS.md, and continue.

10. Instruction files (repo root) — always use them, keep them up to date:
    - AGENTS.md: overall living instruction/status file. Read it FIRST at the
      start of every session/prompt; update it at the END of every phase
      (status, architecture, entities, how to run/test, decisions, limitations,
      next step).
    - BACKEND.md: ALL backend and security rules. Required reading before any
      backend task; update it whenever backend rules, APIs, schema, auth,
      permissions, jobs or security decisions change. It must cover at minimum:
      business_id isolation on every query, backend-enforced permissions/RBAC,
      auth/session + password hashing, API-key hashing/scopes/rate limits,
      input validation, money as minor units, migrations (Alembic) for every
      schema change, secrets only in env (OpenRouter key backend-only), audit
      logging, soft deletes, idempotency, webhook signing, file-upload safety,
      error format, testing requirements, and performance/indexing rules.
    - FRONTEND.md: ALL frontend rules. Required reading before any frontend
      task; update it whenever UI/design/component rules change. It must cover
      at minimum: design tokens/colors (#2E2E2E, #00B14F, #F7F7F7, #E3FAF5),
      rounded cards/pill buttons, reference UI images, component conventions,
      TanStack Query data-fetching, forms/validation, loading/empty/error states,
      accessibility/keyboard use, responsive + mobile bottom nav, PWA rules,
      no secrets in frontend, and permission-aware UI (hide/disable, but backend
      is the real enforcement).
    - Backend-only task: read/update AGENTS.md + BACKEND.md.
      Frontend-only task: read/update AGENTS.md + FRONTEND.md.
      Task touching both: read/update AGENTS.md + BACKEND.md + FRONTEND.md.
    - Never let these files go stale; if code and a .md file disagree, fix the
      .md file in the same commit.

Files I provide: AGENTS.md, BACKEND.md, FRONTEND.md (repo root), UI mockup
images in docs/ui/, feature spec in docs/. Read AGENTS.md + BACKEND.md +
FRONTEND.md fully before anything else and confirm the key rules back to me
in your plan. Use them as-is; refine/update them when rules/status change,
never replace them with generic versions.

First task: plus
docs/ARCHITECTURE.md,
docs/DECISIONS.md and docs/PROGRESS.md capturing the above, plus a proposed
folder structure and entity list.
Do not write application code yet. Stop and show me the plan.
```

## Prompt 1 — Scaffold, Auth, App Shell, Design System

```text
Phase 1: Scaffold the monorepo and app shell only.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both).

- Docker Compose: frontend, backend, worker, PostgreSQL, Redis, MinIO, Mailpit.
- Backend: FastAPI app with health endpoint, settings from env, structured logging,
  SQLAlchemy + Alembic wired, pytest setup.
- Frontend: Vite React TS app, Tailwind, design tokens for our colors
  (#2E2E2E, #00B14F, #F7F7F7, #E3FAF5), rounded cards/pill buttons, dark charcoal
  sidebar layout matching the reference images, business switcher placeholder,
  top bar with Cmd+K search placeholder, responsive + mobile bottom nav.
- Auth: register first owner account, login/logout, password hashing, secure
  httpOnly cookie session or JWT access+refresh, password reset via Mailpit locally,
  protected routes, current-user endpoint. Design auth so 2FA/MFA can be added
  in Phase 2 without rework (note it in AGENTS.md decisions).
- Seed command: owner user + businesses Khutbif AI, Sellwithmi, Agency Services.
- README with exact local run instructions.

Acceptance: docker compose up works; I can register/login; empty dashboard shell
matches the reference design; backend tests pass; frontend builds.
Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 2 — Businesses, Users, Roles & Permissions

```text
Phase 2: Businesses, team members and role-based access control.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both, backend/security heavy).

- Business CRUD: name, slug, logo/color, currency, timezone, status. Add-business flow.
- Business switcher in the UI: "All Businesses" + each business; selection persists
  and scopes all later screens. All-Businesses is read/aggregate view.
- Users: invite by email, accept invite, deactivate user, profile settings.
- Roles per business: Owner, Admin, Manager, Sales, Team Member, Finance, Viewer.
  A user can have different roles in different businesses.
- Permission matrix enforced on the BACKEND (not only hidden UI), e.g.:
  finance.view, finance.edit, contacts.view/edit/delete, deals.view/edit,
  email.send, automations.edit, projects.view/edit, settings.edit, users.manage,
  api_keys.manage, ai.use. Document the matrix in docs/PERMISSIONS.md.
- Audit log table + viewer for admin: who did what, in which business, when.
- Tests: a Sales user in Khutbif AI cannot access Sellwithmi data or finance endpoints.

Acceptance: I can create a business, invite a user with a role, and permission
denials work via API tests. Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 3 — Contacts & Companies (FluentCRM parity)

```text
Phase 3: Contact management like FluentCRM, per business.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both).

- Contacts: first/last name, email, phone, WhatsApp, job title, company, address,
  city, country, language, timezone, website, social links, avatar, owner,
  source, lifecycle stage, lead score, email status (subscribed/unsubscribed/
  bounced/complained/suppressed), consent source + timestamp, notes, files.
- Companies/organizations: name, domain, industry, size, country, address,
  VAT ID, billing details, owner; many contacts per company with a role
  (decision maker, billing, admin...). Company page rolls up contacts/deals/revenue.
- Important: a person is stored once, but their relationship (tags, lists, lifecycle,
  consent, deals) is PER BUSINESS. Unsubscribing in one business must not affect another.
- Tags and Lists per business; bulk add/remove tags, assign owner, export.
- Custom fields per business: text, number, date, dropdown, multi-select, checkbox,
  URL, currency; shown on contact form/profile; usable in filters.
- Segments: saved rule-based filters (fields, tags, lists, lifecycle, activity,
  deal/subscription status) with AND/OR; segment count preview.
- Contact list UI: search, filters, saved views, bulk actions, pagination/virtualization,
  inline tag editing, detail drawer + full profile page with tabs
  (Overview, Finance placeholder, Deals, Projects, Timeline, Notes).
- Activity timeline table that later phases write to (emails, deals, payments, tasks...).
- CSV import with field mapping, duplicate detection by email/phone/domain,
  skip/update/merge options, tag/list assignment on import; CSV export.
- external_id + external_source fields on contacts/companies for later API sync,
  unique per business+source.
- Lead capture forms per business: embeddable form builder (fields, tags/list
  assignment, double opt-in option, honeypot/reCAPTCHA, UTM capture); submission
  creates/updates contact, writes timeline, can trigger automations (Prompt 9).
- Duplicate merge tool. Soft delete + restore. GDPR export/delete for a contact.

Acceptance: import 100 contacts from CSV into Khutbif AI, tag/segment them, edit
custom fields, merge a duplicate; Sellwithmi contacts stay fully separate.
Tests pass. Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 4 — Products, Pipelines, Deals Kanban, Exit Reasons

```text
Phase 4: Products/services catalog + sales pipelines. This is the core.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both).

PRODUCTS:
- Per-business catalog: product/service, type (SaaS plan, one-time, retainer,
  hourly, add-on), pricing plans (price, currency EUR/HUF/USD, interval
  one-time/monthly/yearly/hourly, setup fee, trial days, VAT rate), active/archived.
- Seed Khutbif AI plans: Free €0, ILM €30/mo, Majlis €40/mo, Ummah €50/mo.

PIPELINES:
- MULTIPLE pipelines per business (e.g. Khutbif: Mosque Outreach, Inbound Trials;
  Agency: New Clients, Upsells). Create/rename/archive pipelines.
- Stages per pipeline: add, rename, reorder (drag), delete, color, win probability %,
  stale-after days. Deleting a stage with deals must ask where to move those deals.
- Default cold-outreach stages: New Lead, Contacted, Replied, Interested,
  Demo Booked, Trial, Proposal Sent, Negotiation, Won, Lost.

DEALS:
- Deal: contact and/or company, pipeline, stage, owner, source, expected close date,
  next activity + date, tags, notes, files, lead score.
- Line items: product/plan from catalog or custom item, quantity, unit price,
  discount %, setup fee, billing type. Price is snapshotted. Totals computed:
  one-time total, MRR added, first-year value. Show both on the Kanban card.
- Kanban board matching the reference image: drag & drop (mouse + touch),
  column totals (deal count + MRR + one-time), filters (owner, source, product),
  list/table view, deal detail drawer, quick add.
- Stage history: every move records from/to/who/when. Days-in-stage + stale warning.

EXIT / REJECTION REASONS (important):
- Marking a deal Lost, Disqualified, Archived or Deleted (soft) REQUIRES a reason:
  customizable reason list per business (seed: Price too high, No budget, No need,
  Bad timing, Chose competitor, Missing feature, No reply, Wrong fit, Trust/concern,
  Other) + optional note, competitor name, follow-up/retry date.
- Store exit stage, reason, note, who, when. These records feed funnel + AI analysis.
- Won deals: capture won reason optional; trigger placeholder event deal.won
  (automations/projects come in later phases).

Acceptance: create 2 pipelines for Khutbif AI, add/delete/reorder stages, drag deals,
attach "Majlis €40/mo + €99 setup" and see €99 + €40 MRR on the card, lose a deal
with a reason and see it in history. Tests pass. Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 5 — Subscriptions, Invoices, Payments, Expenses

```text
Phase 5: Contact finance and revenue engine.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both, finance/security heavy).

- Subscriptions: contact/company, product/plan, price snapshot, interval, status
  (trialing, active, past_due, paused, cancelled, churned), start, trial end,
  next renewal, cancel reason. Create manually or from a Won deal.
  Upgrade/downgrade/pause/resume/cancel actions with history.
- Invoices: number, line items, VAT, dates, status (draft/sent/paid/overdue/void),
  PDF generation, send by email, record payment (Stripe placeholder, bank transfer,
  cash, manual), refunds, partial payments, outstanding balance.
- Payments table is the single source of truth for collected revenue.
- Expenses per business: category, amount, date, recurring expenses, vendor, note.
- Contact/company Finance tab like the reference image: LTV, MRR contributed,
  outstanding, active subscriptions, payment history, invoices.
- Revenue calculations service with tests: MRR (yearly normalized to monthly,
  trials count €0), ARR, one-time revenue, churned/expansion/contraction MRR,
  revenue by business/product/contact/salesperson, multi-currency conversion to a
  base currency with stored exchange-rate snapshot.
- Renewal + failed-payment states ready for automations later.

Acceptance: Won deal -> subscription + invoice -> record payment -> contact LTV/MRR
update; yearly €480 plan counts as €40 MRR; revenue-by-person report is correct.
Tests pass. Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 6 — Dashboards + Funnel Chart

```text
Phase 6: Dashboards. Match the reference dashboard image.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both).

- Global dashboard (All Businesses) + per-business dashboard, date range picker
  with previous-period comparison.
- KPI cards: total revenue, MRR/ARR, one-time revenue, profit (revenue - expenses),
  outstanding, active customers/subscriptions, churn, open pipeline + weighted forecast.
- Revenue chart by business, revenue-by-business donut, top customers,
  revenue per salesperson, cold-email activity summary (data from later phase,
  show zeros/empty state now), Needs Attention alerts (payment failed, trial ending,
  stale deal, overdue invoice/task), AI Briefing placeholder card.
- FUNNEL CHART (required): per pipeline selector; visual funnel with, for each stage:
  current contact/deal count in stage, entered in period, conversion % to next stage,
  exited lost from this stage, average days in stage, MRR value in stage.
  Clicking a stage filters/opens the deal list for that stage.
  Build it from stage-history so period funnel is historically correct.
- Lost/exit analysis panel: exits by reason (bar chart), by stage, by pipeline,
  by period; table of recent lost deals with reason + note.
  (AI summary of rejection reasons comes in the AI phase; structure the data/API now.)
- All numbers must reconcile with payments/deals tables; add tests for funnel math.

Acceptance: funnel shows correct counts/conversions for seeded deals moved through
stages; dashboard totals match finance data. Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 7 — Email Management Inside the App (Sending)

```text
Phase 7: Email sending infrastructure + campaigns + cold sequences.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both, backend/email-security heavy).

- Sending accounts per business: SMTP accounts and provider adapters
  (Amazon SES / Resend) behind one interface; from name/email, reply-to,
  daily limit, sending window (days/hours/timezone), status, SPF/DKIM/DMARC
  check display. Cold outreach uses separate domains/inboxes, never the main domain.
- Email templates with variables ({{first_name}}, {{company}}, custom fields,
  fallbacks), snippet library, plain-text + HTML versions, preview + test send.
- Campaigns (opted-in): send to list/tag/segment with exclusions, schedule,
  A/B subject test, unsubscribe + preference links, open/click tracking,
  bounce/complaint handling via provider webhooks, campaign report.
- Cold sequences: multi-step with wait days, A/B variants per step, inbox rotation,
  throttling + random delay, stop on reply/bounce/unsubscribe/deal-stage-change,
  suppression enforcement, never email existing customers of that business unless
  explicitly included, per-step analytics (sent/delivered/bounce/open/reply/positive).
- Sending runs in the worker queue with rate limits, retries, and a job/queue
  status page. Every sent email is logged on the contact timeline.
- Suppression list per business, checked before every send.

Acceptance: with Mailpit locally, run a 3-step sequence to test contacts with limits
and stop-on-reply logic verified by tests; campaign to a segment sends and reports.
Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 8 — Unified Inbox + Reply Sync

```text
Phase 8: Unified inbox, like the reference inbox image.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both).

- Connect mailboxes per business via IMAP (poll/IDLE in worker) and/or provider
  inbound webhooks; sync replies into threads matched to contact/deal/sequence.
- Inbox UI: thread list with filters (All, Interested, Questions, Unread, Mine),
  thread view, reply from inside the app (correct sending account), templates,
  scheduled send, snooze, assign thread, internal notes.
- One-click actions from a thread: move deal stage, create task, add tag,
  stop/start sequence, book meeting placeholder, mark lost with reason.
- Reply detection stops cold sequences automatically and writes timeline events.
- 1-to-1 emails sent from contact/deal pages appear in inbox + timeline.
- Unread badges, notifications for new replies.

Acceptance: reply to a sequence email (Mailpit/test mailbox) -> thread appears in
inbox, sequence stops, deal can be moved from the thread. Tests pass.
Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 9 — Automations

```text
Phase 9: Automation builder connecting CRM + email + finance + projects.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both).

- Visual builder: Trigger -> Conditions/Branches -> Actions -> Delays -> Exit.
  (Start with a clean node/list builder if full canvas is too much, but the data
  model must support branches.)
- Triggers: contact created, form submitted, tag/list added, segment joined,
  email replied/opened/clicked, deal created/stage changed/won/lost,
  subscription trial ending/renewed/payment failed/cancelled, invoice overdue,
  task overdue/completed, date-based (X days before renewal), webhook, manual.
- Conditions: business, tags, fields, lifecycle, lead score, plan, deal value.
- Actions: send email, start/stop sequence, add/remove tag/list, move deal stage,
  create deal/task/project, assign owner, create subscription/invoice,
  internal notification, call webhook, update field, wait.
- Run log per contact/automation with step results and errors; pause/resume;
  test mode on a test contact; retry failed steps.
- Seed templates: Positive reply -> move to Interested + task + notify;
  Deal won -> onboarding project + subscription + welcome email;
  Trial ending -> email + task; Payment failed -> dunning day 0/3/7;
  Renewal in 30 days -> reminder + upsell deal; No reply -> nurture segment.

Acceptance: positive-reply and deal-won automations run end-to-end in tests.
Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 10 — Projects & Tasks

```text
Phase 10: Project management (FluentBoards parity).
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both).

- Projects per business, linked to contact/company/deal; created manually,
  from template, or by automation when a deal is won.
- Boards with custom stages; Kanban + List + Table + Calendar views.
- Tasks: assignees, watchers, priority, labels, due/start dates, subtasks/checklists,
  comments with @mentions, attachments, custom fields, recurring tasks,
  dependencies (blocked by), templates, activity log.
- My Tasks across all businesses; mentions inbox; overdue highlighting.
- Time tracking: timer + manual entries, billable flag, hourly rate,
  timesheet report, project hours vs estimate and profitability vs deal revenue.
- Project templates seeded: Khutbif mosque onboarding, Sellwithmi setup,
  Agency website delivery.

Acceptance: won deal creates onboarding project from template; tasks assigned,
timed, and shown in My Tasks. Tests pass. Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 11 — AI via OpenRouter

```text
Phase 11: AI features using OpenRouter (backend only).
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both, AI/security heavy).

- OpenRouter client service: API key from env, model configurable per task type
  (cheap/fast model for classification, stronger model for summaries/copilot),
  structured JSON outputs with schema validation, retries/timeouts, fallback model,
  per-business usage + cost log, prompt templates versioned in code, PII minimization.
- Reply classification in inbox: Interested / Question / Not interested /
  Wrong person / Out of office / Unsubscribe / Referral + confidence;
  auto-actions only above a confidence threshold I can configure.
- AI suggested replies with Approve/Edit/Send. Never auto-send without my approval
  unless an automation explicitly enables it.
- Cold-email personalization: generate first line / full draft per contact using
  contact/company/custom fields, with approval queue.
- Rejection analysis: AI summary of lost/exit reasons per business/pipeline/period:
  common reasons with counts and %, example notes, stage where losses happen,
  suggested fixes (offer, pricing, follow-up). Numbers must come from our data;
  the AI only summarizes, it must not invent counts. Cache results, regenerate button.
- Contact/company AI summary + next best action; daily AI briefing on dashboard.
- AI copilot chat (Cmd+K): answer questions from CRM data via backend tools
  (revenue, stale deals, churn, funnel) respecting user permissions;
  propose actions, execute only after confirmation. Log all AI actions in audit log.
- Lead scoring/enrichment suggestions from existing fields/notes (no scraping yet).

Acceptance: classify test replies correctly, generate a rejection summary that
matches seeded lost-reason counts, copilot answers a revenue question correctly
for a permitted user and refuses finance data for a non-finance user.
Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 12 — Per-Business API + Contact Sync + Webhooks

```text
Phase 12: Public API so each business/product can sync contacts.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md (backend/API-security heavy) + FRONTEND.md for the API settings UI.

- API keys per business: create/revoke, name, scopes (contacts:read/write,
  companies:read/write, deals:read/write, events:write), last-used, rate limits.
  A key can only access its own business. Store hashed keys only.
- REST endpoints under /api/v1/businesses/{business_id}/... :
  contacts CRUD + upsert by external_id or email, bulk upsert (sync) with
  per-item results, companies CRUD/upsert, tags/lists attach, deals create/update,
  events (signup, trial_started, payment, usage) that write to timeline and can
  trigger automations.
- Idempotency-Key support on writes; consistent error format; OpenAPI docs;
  pagination, filtering, updated_since for incremental sync.
- Outgoing webhooks per business: contact/deal/subscription events, signed payloads,
  retry with backoff, delivery log, test button. (For n8n/Zapier/Make + our products.)
- API settings UI per business: keys, webhook endpoints, docs link, usage stats.
- Tests: Khutbif AI key cannot read/write Sellwithmi contacts; bulk upsert
  creates + updates without duplicates; webhook signature verifies.

Acceptance: simulate Khutbif AI syncing 50 mosque contacts via API twice with no
duplicates, then a trial_started event appears on the timeline.
Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 13 — PWA, Notifications, Search, Polish

```text
Phase 13: PWA and product polish.
Read first, follow, and update at the end: AGENTS.md + FRONTEND.md (frontend/PWA heavy) + BACKEND.md for push/notifications/search APIs.

- Installable PWA: manifest, icons, splash, service worker; offline read cache for
  dashboard/lists; queue simple actions offline (complete task, add note, move deal)
  and sync with status indicator.
- Push notifications: new positive reply, task due, payment failed, mention.
  Notification center + per-user preferences; email digest option.
- Global search + Cmd+K command palette: contacts, companies, deals, tasks,
  actions (new contact/deal/task, switch business), permission-aware.
- Calendar connection (Google) + booking link per user/business that creates
  contact/deal/task on booking. (If too large, split and tell me.)
- UI polish pass against reference images: empty states, skeletons, toasts,
  keyboard shortcuts, accessibility, mobile layouts for every screen.
- FluentCRM/FluentBoards CSV migration guide + import presets.

Acceptance: install PWA on phone, receive push for a test reply, complete a task
offline and see it sync. Update AGENTS.md, BACKEND.md/FRONTEND.md (as applicable above) + docs/PROGRESS.md and stop.
```

## Prompt 14 — Hardening, Deployment, Launch Checklist

```text
Phase 14: Production readiness.
Read first, follow, and update at the end: AGENTS.md + BACKEND.md + FRONTEND.md (both, security heavy).

- Security review: auth/session, permission checks on every endpoint, API key
  handling, rate limiting, input validation, file upload safety, audit log coverage,
  secrets management, dependency audit.
- Performance: indexes for business-scoped queries, pagination everywhere,
  N+1 check, dashboard/funnel query performance with seeded large data.
- Backups: automated Postgres backup + documented restore test; full data export.
- Deployment: production Docker setup / VPS guide, HTTPS, env checklist,
  worker + scheduler processes, log/error monitoring hooks, health checks.
- E2E Playwright tests for: login, import contacts, pipeline drag + lose with reason,
  funnel numbers, sequence stop-on-reply, won deal -> project + subscription,
  API sync isolation.
- Final docs: README, admin guide, API guide, AGENTS.md + docs/PROGRESS.md completed,
  known limitations + Phase 2 backlog (WhatsApp, client portal, Gantt,
  Szamlazz.hu/Billingo invoicing, MCP server).

Acceptance: production deploy from docs works on a clean server; E2E suite passes.
Stop and give me the launch checklist.
```

## Prompt 15 — Phase 2 Extras (optional, only after launch)

```text
Phase 15 (optional): Read first, follow, and update at the end:
AGENTS.md + BACKEND.md + FRONTEND.md (both). Pick ONE item per session, in
the order I choose; do not build all of these at once:
- WhatsApp Business + omnichannel inbox (Instagram/Facebook/chat)
- Client portal (client login: their project, files, invoices, approvals)
- Gantt view with task dependencies; public roadmap/feedback board
- Hungarian invoicing integration (Szamlazz.hu or Billingo) + bank/Wise feeds
- MCP server so AI agents can query/update the CRM with scoped permissions
- Call recording/transcription -> AI notes/tasks; affiliate/partner tracking
Each item: same rules as before (business isolation, permissions, tests,
AGENTS.md/BACKEND.md/FRONTEND.md updated, stop and report).
```

---

## Notes for Geráld

- **Commit after every prompt.** If a phase goes wrong, you can roll back one step instead of losing everything.
- After Prompt 4 you already have a usable pipeline; after Prompt 6 you have the funnel + money view; email (7–8) is the hardest part, expect iterations there.
- Give the agent the 4 UI images with Prompt 0/1 so the design stays consistent.
- Keep your OpenRouter key only in the backend `.env`, never in prompts or frontend code.
