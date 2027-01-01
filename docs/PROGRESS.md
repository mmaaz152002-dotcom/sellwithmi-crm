# Progress
- Phase 0: instruction files, spec, UI mockups in repo; architecture/decisions docs.
- Phase 1: scaffold (FastAPI/React/Docker Compose), auth, app shell, dashboard shell, seed.
- Phase 2: businesses CRUD, memberships, roles/permissions (backend-enforced),
  invites, audit log, Settings UI. Tests: backend pytest + frontend build.
- Phase 3: contacts & companies (person-once + per-business relationship, tags/lists,
  custom fields, segments, timeline/notes, CSV import/export, bulk, merge, GDPR,
  lead forms, sample seed, full Contacts UI). Backend pytest 12 passed, frontend build passed.
- Phase 4: products catalog, multiple pipelines + stage CRUD/reorder/delete-with-move,
  deals Kanban (drag-drop optimistic/rollback, board totals, filters, list view, drawer),
  snapshotted line items + server totals, immutable stage history, exit reasons required
  (lost/disqualified/archived/deleted, stored for funnel/AI), reopen, won hooks, seed
  Khutbif plans/pipelines/sample deals, Products UI, contact Deals tab.
  Backend pytest 18 passed, frontend build passed, migration 0003 up/down/up verified.
- Phase 5: subscriptions (lifecycle, pause/resume/cancel/change-plan, events),
  won-deal -> subscriptions + draft invoice, invoices (numbering, VAT, PDF,
  partial/overdue/void/refunded), payments (source of truth, refunds, failed ->
  past_due + dunning records, external_id idempotency), expenses + profit,
  finance summary (MRR/ARR/collected/outstanding/churn/expansion, revenue by
  product/person/business/contact, per-currency grouping), contact finance,
  idempotent renewal job, Finance UI + contact Finance tab + real dashboard KPIs.
  Backend pytest 26 passed, frontend build passed, migration 0004 up/down/up.
- Phase 6: analytics API (dashboard KPIs + prev-period comparison, 12m revenue
  by business, funnel cohort conversion/lost/avg-days/MRR per stage from stage
  history, lost-reason analysis + AI-ready payload, forecast weighted/commit/
  best/worst, CSV exports, finance redaction without finance.view), dashboard
  UI (mockup 01) + Reports page + funnel click-through to filtered board.
  Backend pytest 31 passed, frontend build passed, seed smoke passed.
- Phase 7: email sending inside the app — SMTP sending accounts per business
  (Fernet-encrypted passwords, never returned; daily limits + warmup ramp +
  rotation), sending domains with real SPF/DKIM/DMARC DNS check, templates
  (variables/fallbacks/spintax, allowlist HTML sanitization, preview, test
  send), campaigns (segment/list/tag/all-subscribed audience + exclusions,
  schedule, A/B subject, signed open/click tracking, unsubscribe confirm +
  one-click), cold sequences (multi-step delays, A/B per step, sending
  window/timezone, sequence+account caps, exclude customers, stop on
  bounce/unsubscribe; stop-on-reply consumed in Phase 8), per-business
  suppression checked at audience + send time, bounce/complaint webhook
  (shared-secret), DB job queue + worker polling + manual process-queue,
  analytics per campaign/sequence/step/account, Email UI (7 tabs) + contact
  profile suppress/unsuppress, sample seed (inactive Mailpit account, draft
  campaign/sequence, no real sends).
  Backend pytest 41 passed (10 new Phase 7), frontend build passed,
  migration 0005 up/down/up, seed x2 + live smoke (health phase 0-7) passed.
- Phase 8: unified inbox + reply sync — IMAP mailboxes per business
  (Fernet-encrypted passwords, UID-cursor sync in worker + manual sync,
  injectable fake client in tests) + signed inbound webhook, one processing
  pipeline (Message-ID dedupe, threading by headers/subject, contact + send
  matching, heuristic classification interested/question/not-interested/
  auto-reply, genuine replies mark sends replied + stop sequences + timeline
  + notifications, OOO does not, removal requests suppress), conversations
  API (filters/assign/snooze/archive/labels/notes), reply/forward/compose
  with threading headers + templates + scheduled send, one-click actions
  (move/create deal, next action, tag/list, start/stop sequence, mark
  won/lost with exit reason, suppress/unsubscribe), notifications + unread
  badges, 3-pane Inbox UI matching mockup 04 (AI panel labeled Phase 11),
  sample conversations seed. Backend pytest 51 passed (10 new Phase 8),
  frontend build passed, migration 0006 up/down/up, seed x2 + live smoke
  (health phase 0-8, 3 sample threads) passed.
- Phase 9: automations — per-business trigger/conditions/steps engine with
  enrollment/run/step logs, event dedupe, wait delays (worker + manual),
  scheduled scans (trial/renewal/overdue/no-reply), dry-run test mode,
  signed webhook trigger + SSRF-guarded signed webhook-out, branch steps,
  re-entry policies, loop protection, AI step placeholder (Phase 11),
  7 seeded draft templates, builder UI + template gallery + run history +
  contact-profile enroll. Backend pytest 61 passed (10 new Phase 9),
  frontend build passed, migration 0007 up/down/up, seed x2 (7 draft
  templates, 0 active) + health phase 0-9 passed.
- Phase 10: projects & tasks — projects (links/status/owner/members/
  budget/rates), 3 seeded templates + instantiate + create-from-won-deal,
  board stages add/rename/reorder/delete-with-move, tasks (standalone CRM
  tasks, assignees/priority/labels/custom fields/checklist/subtasks/
  dependencies cycle check/recurring spawn/comments @mentions/attachments
  local upload with limits + permission-checked download), time tracking
  (one running timer, manual, billable/rate snapshots, timesheet),
  profitability (collected linked - time cost - linked expenses, redacted
  without finance.view), My Tasks/calendar/overdue scan, automation +
  inbox next-action create real tasks, dashboard tasks live. Frontend
  /projects cards/board/list/calendar/My Tasks/templates/task drawer,
  deal-drawer create-project, contact Projects tab, dashboard Tasks
  widget. Backend pytest 68 passed (7 new Phase 10), frontend build
  passed, migration 0008 up/down/up, seed x2 idempotent, live smoke
  health phase 0-10 + sample project/my-tasks passed.
- Phase 11: AI via OpenRouter — backend-only client (env key, per-task
  models, injectable transport, structured JSON + repair retry, usage/cost
  log without prompt/secrets, per-business budget cap + rate limit,
  prompt-injection guardrails), inbound auto-classify with heuristic
  fallback, suggested replies, cold-email personalization, rejection
  summary validated against DB counts + cache, contact summary/next action,
  daily briefing, copilot over permission-scoped data tools, automation AI
  step real (classify/summarize/draft, never auto-send), AI settings per
  business. Frontend: dashboard briefing + rejection cards, Reports
  rejection, inbox AI panel, contact AI summary, email personalization,
  copilot drawer, Settings AI section; not-configured states everywhere.
  Backend pytest 75 passed (7 new Phase 11, fake transport), frontend build
  passed, migration 0009 up/down/up, seed x2 idempotent, live smoke health
  phase 0-11 + login passed. Needs Geráld OPENROUTER_API_KEY in backend .env.
- Phase 12: per-business API + contact sync + webhooks — API keys (shown
  once, hashed, scopes, expiry, IP allowlist, rate limit, usage,
  revoke/rotate, audit), public API /api/public/v1 (contacts CRUD/upsert/
  bulk-upsert 500 per-row, tags/lists, companies CRUD/upsert, deals
  create/move lost-reason, events/track timeline + custom_event automation,
  subscriptions finance:read, updated_since/cursor sync, tombstones,
  Idempotency-Key replay), outgoing webhooks (HMAC-signed, delivery log,
  worker retry backoff, test ping, SSRF guard, auto-disable), Settings UI
  (keys/webhooks/deliveries/usage/curl examples). Backend pytest 81 passed
  (6 new Phase 12), frontend build passed, migration 0010 up/down/up,
  seed x2 idempotent, live smoke health 0-12 + 50-contact sync twice no
  duplicates + trial_started event.
- Phase 13: PWA + notifications + search + calendar/booking + Fluent
  migration + polish — manifest SellWithMI CRM (192/512/maskable icons),
  hand-written service worker (app-shell cache, offline page, /api network
  -only never cached), install prompt + update toast; push subscriptions
  per user/device, VAPID env (backend/generate_vapid.py), pywebpush sender
  (fake in tests, graceful unconfigured), per-user preferences (replies,
  tasks due, payment failed, trial ending, mentions; email digest stored,
  sender later), central notification service with dedupe + deep links,
  payment-failed + trial-ending scans wired; Cmd+K global search
  (permission-scoped grouped contacts/companies/deals/projects/tasks/
  conversations/products/invoices, keyboard nav, recents, quick actions);
  unified calendar month/list (tasks, bookings, deal actions/close, trials,
  renewals, scheduled email; no Google sync yet); booking pages per
  business/user (slug, duration/buffer, timezone, availability, public
  /book/:slug creates contact+deal+task+notification, double-book 409,
  cancel/reschedule token links); FluentCRM contacts preset + FluentBoards
  tasks preset importers with wizard buttons; route code-splitting (no
  chunk warning; Dashboard/Recharts 456 kB is the largest chunk), skeletons,
  dark mode, mobile bottom nav + More sheet, focus rings/aria, error
  boundary, 404. Backend pytest 87 passed (6 new Phase 13), frontend build
  passed, dist verified manifest/sw/offline/icons, migration 0011
  up/down/up, seed x2 idempotent, live smoke health 0-13 + search +
  calendar + booking book/cancel + prefs.
- Phase 14: hardening/deployment/launch — production config validation
  (fail-fast weak SECRET_KEY/default passwords/DEBUG/wildcard CORS/no
  secure cookie), security headers + request IDs + structured request
  logging, failed-login + auth + public-endpoint rate limiting, TOTP 2FA
  (setup/enable/disable, login challenge, hashed recovery codes, encrypted
  secret) + session list/revoke/revoke-others with device metadata,
  /health/ready (DB + AI/push/SMTP configured flags), worker graceful
  SIGTERM shutdown, pinned backend deps + requirements-dev, pip-audit
  (1 transitive Pillow CVE-2026-137940, no fix version, ImageMath unused;
  npm audit blocked by registry policy in build env), secrets scan clean.
  Docker foolproofing: frontend now nginx production build proxying /api
  to backend (fixes Vite dev-proxy localhost bug in containers), backend
  non-root + entrypoint (wait-for-Postgres, migrations, optional seed),
  healthchecks + depends_on conditions, .dockerignore files, uploads
  volume, env_file optional locally, port overrides; docker-compose.prod.yml
  with Caddy auto-HTTPS (DOMAIN), restart policies, required-secret guards.
  scripts/backup.py (pg_dump/SQLite copy), scripts/e2e_smoke.py,
  app.remove_sample_data (dry-run default), DEPLOYMENT.md (Windows Docker
  PowerShell exact commands + troubleshooting, VPS/Hetzner + domain,
  updates, backup/restore), LAUNCH-CHECKLIST.md, complete .env.example
  with secret-generation instructions, final README. Backend pytest 93
  passed (6 new Phase 14), frontend build passed, migration 0012
  up/down/up, seed x2 idempotent, sample removal deleted 57 rows then 0,
  E2E smoke ALL PASS on seeded SQLite server, backup script verified.
  Docker/Postgres still untested in build env (no Docker) — compose YAML
  validated statically; Geráld's Docker Desktop hello-world passed, first
  `docker compose up --build` is the real Docker test.
- ALL PHASES 0-14 COMPLETE. Next: parent click-through preview + final zip;
  Geráld runs docker compose; Phase 15 extras optional after launch.
