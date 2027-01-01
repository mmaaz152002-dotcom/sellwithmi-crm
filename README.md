# SellWithMI CRM — Agency CRM + Project Management

Multi-business agency OS for Khutbif AI, Sellwithmi, Agency Services and
future products: each business separate, one global view of money, pipeline
and marketing. FastAPI + React TSX/Vite + PostgreSQL (SQLite locally),
Docker Compose, PWA.

**Status: Phases 0-14 complete.** See `docs/PROGRESS.md`, `DEPLOYMENT.md`,
`LAUNCH-CHECKLIST.md`. Instruction files: `AGENTS.md` (always),
`BACKEND.md` (backend/security), `FRONTEND.md` (frontend/design).

## Features
- **Multi-business + roles:** business switcher, Owner/Admin/Manager/Sales/
  Team/Finance/Viewer, backend-enforced permissions, invites, audit log, 2FA TOTP
- **Contacts/companies:** tags, lists, custom fields, segments, lead scoring,
  lead-capture forms, CSV import/export (FluentCRM preset), merge, GDPR, timeline
- **Pipelines/deals:** multiple pipelines per business, add/delete/reorder
  stages, drag-drop Kanban, priced product line items (MRR/one-time),
  stage history, required lost/exit reasons
- **Finance:** subscriptions, invoices + PDF, payments/refunds, expenses,
  contact finance (LTV/MRR), revenue per product/person/business, renewals,
  unified all-business ledger (manual income/expenses, categories,
  CSV/XLSX import with Hungarian amount/date parsing, paid-only profit)
- **Dashboard (single analytics home, incl. Insights):** global + per-business KPIs, funnel chart
  (entered/current/conversion/lost/avg-days/MRR per stage), lost-reason
  analysis, weighted forecast, CSV export
- **Email in-app:** All-Businesses Email/SMTP connections (SMTP/SES SMTP/SES API + IMAP) with identities assigned per business/user, system identity for reset/invite mail, SPF/DKIM/DMARC check,
  templates, campaigns, cold sequences (rotation/caps/windows/A-B),
  suppression, open/click tracking, unsubscribe, bounce webhook
- **Unified inbox:** IMAP sync + webhook, threading, reply detection stops
  sequences, assign/snooze, reply/compose, one-click deal/tag/suppress actions
- **Automations:** triggers/conditions/waits/branches, templates (positive
  reply, deal won, trial ending, payment failed, renewal, nurture), dry-run, logs
- **Projects/tasks:** boards, templates, subtasks/checklists/dependencies/
  recurring, comments/mentions, attachments, time tracking, profitability,
  My Tasks, calendar, booking pages
- **AI (OpenRouter, backend-only):** reply classification, suggested replies,
  personalization, rejection-reason summary, contact summary, daily briefing,
  copilot, usage/budget caps; graceful not-configured state
- **Per-business API:** scoped API keys, contact sync/bulk upsert, tombstones,
  signed outgoing webhooks with delivery log/retries
- **PWA/polish:** installable, offline shell, push notifications, Cmd+K search,
  dark mode, mobile nav, FluentBoards import

## Run with Docker (recommended, Windows/Mac/Linux)
```powershell
pip install Pillow; python scripts/generate_icons.py   # PWA icons are generated, not in git
copy .env.example .env   # PowerShell; cp on Mac/Linux. Edit SECRET_KEY + seed password
docker compose up --build
# open http://localhost:5173  (Mailpit http://localhost:8025, API docs http://localhost:8000/docs)
```
Migrations run automatically; deployment never seeds or deletes data.
First run only: `docker compose exec backend python -m app.bootstrap`
(owner + businesses + defaults, no sample data), then log in with
`SEED_OWNER_EMAIL` / `SEED_OWNER_PASSWORD` from `.env`.
Full guide + troubleshooting: `DEPLOYMENT.md`.

## Run locally without Docker (SQLite)
```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
DATABASE_URL=sqlite:///./agency_crm.db .venv/bin/alembic upgrade head
DATABASE_URL=sqlite:///./agency_crm.db .venv/bin/python -m app.bootstrap
DATABASE_URL=sqlite:///./agency_crm.db .venv/bin/uvicorn app.main:app --reload --port 8000
# second terminal: cd frontend && npm install && npm run dev
```

## Production
VPS + domain + Caddy auto-HTTPS: `docker compose -f docker-compose.prod.yml up -d --build`
after setting production `.env` values. Step-by-step in `DEPLOYMENT.md`;
pre-launch items in `LAUNCH-CHECKLIST.md`.

## Public API + webhooks (Phase 12)

Each business has its own API keys (Settings → API & webhooks, owner/admin).
A key only accesses its own business. Create a key, copy it once, then:

```bash
export CRM_URL=http://localhost:8000
curl -X POST "$CRM_URL/api/public/v1/contacts/bulk-upsert" \
  -H "Authorization: Bearer <YOUR_API_KEY>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: sync-001" \
  -d '{"contacts":[{"external_id":"mosque-1","external_source":"khutbif-app",
       "first_name":"Ahmed","email":"ahmed@mosque.example","tag_names":["Mosque"]}]}'

curl -X POST "$CRM_URL/api/public/v1/events/track" \
  -H "Authorization: Bearer <YOUR_API_KEY>" -H "Content-Type: application/json" \
  -d '{"event_name":"trial_started","contact_external_id":"mosque-1",
       "contact_external_source":"khutbif-app","properties":{"plan":"majlis"}}'

# Incremental sync pull + deletions
curl "$CRM_URL/api/public/v1/contacts?updated_since=2027-01-01T00:00:00Z&limit=100" \
  -H "Authorization: Bearer <YOUR_API_KEY>"
curl "$CRM_URL/api/public/v1/sync/tombstones?since=2027-01-01T00:00:00Z" \
  -H "Authorization: Bearer <YOUR_API_KEY>"
```

Scopes: `contacts:read/write`, `companies:read/write`, `deals:read/write`,
`events:write`, `finance:read`. OpenAPI docs at `/docs` (tag `public-api`).
Outgoing webhooks (Settings → API & webhooks) POST a JSON envelope
`{id,type,business_id,created_at,data}` signed with
`X-CRM-Signature: sha256=HMAC_SHA256(secret, X-CRM-Timestamp + "." + body)`;
verify it with the secret shown once at creation. Deliveries retry with
backoff via the worker and are visible in the delivery log.

## Tests & smoke
```bash
cd backend && .venv/bin/python -m pytest -q        # 93 tests
cd frontend && npm run build                        # typecheck + production build
CRM_URL=http://localhost:8000 CRM_EMAIL=owner@example.com CRM_PASSWORD=... python scripts/e2e_smoke.py
python scripts/backup.py backups                    # DB backup (pg_dump / SQLite copy)
docker compose exec backend python -m app.reset_fresh --yes   # MANUAL one-time wipe of all business data (keeps login/businesses/defaults)
```

## Architecture
- `backend/app/` FastAPI routers + services (email, inbox, automations, AI,
  projects, API/webhooks, notifications), SQLAlchemy models, Alembic migrations,
  DB-polled worker (`python -m app.worker`)
- `frontend/src/` React + TanStack Query + Tailwind, lazy routes, PWA service worker
- Money = integer minor units + currency; payments are revenue truth;
  every record business-scoped; stage history + exit reasons immutable

## Limitations / Phase 15
Stripe checkout, Számlázz.hu/Billingo invoicing, WhatsApp/omnichannel,
client portal, Gantt, MCP server, Google Calendar sync, Resend adapter,
S3 attachments, Redis queue — see `LAUNCH-CHECKLIST.md`.
Docker/Postgres path validated statically in build env (no Docker there);
SQLite path fully tested. Verify on first `docker compose up`.
