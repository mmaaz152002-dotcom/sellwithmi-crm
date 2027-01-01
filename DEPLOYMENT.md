# Deployment Guide

## Option A — Run on your Windows PC with Docker (first click-around)

Prereqs: Docker Desktop running ("Engine running"), WSL2. Verify in PowerShell:
`docker --version` and `docker run hello-world`.

```powershell
cd agency-crm-app
copy .env.example .env
notepad .env   # set SECRET_KEY (long random), SEED_OWNER_EMAIL, SEED_OWNER_PASSWORD
docker compose up --build
```

First start builds images, waits for Postgres, runs migrations. Deployment
never seeds or deletes data. First run only, create owner + businesses +
defaults (no sample data): `docker compose exec backend python -m app.bootstrap`.
Then open
**http://localhost:5173** and log in with your seed email/password.
Mailpit (captured email): http://localhost:8025 · API docs: http://localhost:8000/docs

Stop with Ctrl+C, or `docker compose down` (add `-v` only to wipe all data).
Restart later: `docker compose up` (no rebuild needed unless code changed).

### Troubleshooting (Windows)
- `docker : The term 'docker' is not recognized` → close PowerShell, open a
  **new** window (PATH refresh), start Docker Desktop first.
- Installer exit code 8 → restart PC after WSL install, run PowerShell as
  Administrator, retry; or use the installer from docker.com as admin.
- `winget: command not found` in Ubuntu terminal → you're in WSL; type `exit`,
  use Windows PowerShell (`PS C:\...>` prompt).
- Port already in use (5173/8000/5432) → set `FRONTEND_PORT`/`BACKEND_PORT`/
  `POSTGRES_PORT` in `.env`, or stop the other app. Check: `netstat -ano | findstr :5173`
- Backend unhealthy / login fails → `docker compose logs backend --tail 50`.
  Production-mode config errors are printed clearly at startup.
- Changed `.env` but nothing changed → `docker compose up -d --force-recreate`.

## Option B — Local without Docker (SQLite, for development)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:DATABASE_URL="sqlite:///./agency_crm.db"
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m app.bootstrap
.venv\Scripts\uvicorn app.main:app --reload --port 8000
# second terminal:
cd frontend; npm install; npm run dev
```

## Option C — Production VPS (Hetzner) + domain + auto-HTTPS

1. Create a Hetzner Cloud server (CX22 or bigger, Ubuntu 24.04), add your SSH key.
2. DNS: A record `crm.yourdomain.com` → server IP. Wait for propagation.
3. SSH in, install Docker:
   ```bash
   curl -fsSL https://get.docker.com | sh
   ```
4. Copy the project to the server (git clone / scp zip), then:
   ```bash
   cd agency-crm-app
   cp .env.example .env
   nano .env
   ```
   Set: `DOMAIN=crm.yourdomain.com`, `ENVIRONMENT=production`, `DEBUG=false`,
   strong `SECRET_KEY`, `POSTGRES_PASSWORD`, `SEED_OWNER_*`,
   `COOKIE_SECURE=true`, `FRONTEND_URL=https://crm.yourdomain.com`,
   `CORS_ORIGINS=https://crm.yourdomain.com`,
   `PUBLIC_BASE_URL=https://crm.yourdomain.com`,
   `EMAIL_CREDENTIAL_ENCRYPTION_KEY`, `EMAIL_WEBHOOK_SECRET`,
   `OPENROUTER_API_KEY`, VAPID keys.
5. Start: `docker compose -f docker-compose.prod.yml up -d --build`
   Caddy obtains Let's Encrypt HTTPS automatically. Open https://crm.yourdomain.com
6. First run only: `docker compose -f docker-compose.prod.yml exec backend python -m app.bootstrap`
   (owner + businesses + defaults, no sample data). After first login:
   change owner password, enable 2FA (Settings → Security), invite team.

### Updates
```bash
git pull   # or copy new files
docker compose -f docker-compose.prod.yml up -d --build
```
Migrations run automatically on backend start. Back up before updating.

## Backups & restore

Daily backup (cron on VPS, Task Scheduler on Windows):
```bash
DATABASE_URL=postgresql://crm:PASSWORD@localhost:5432/crm python scripts/backup.py backups
# Docker alternative:
docker compose exec postgres pg_dump -U crm -Fc crm > backups/crm-$(date +%F).dump
```
Copy backups off-server (Hetzner Storage Box / S3 / another machine).
Also back up the `uploads` volume and your `.env` (secrets!) separately.

Restore Postgres:
```bash
docker compose exec -T postgres pg_restore -U crm -d crm --clean --if-exists < backups/crm-YYYY-MM-DD.dump
docker compose restart backend worker
```
Restore SQLite: stop backend, replace the `.db` file with the backup copy, start.
**Test a restore before launch** and monthly after.

## Fresh-start reset (manual, one-time)
Deployment never seeds or deletes data. To wipe ALL business data for a
fresh start (keeps owner login, businesses, memberships, pipelines/stages,
exit reasons, finance categories):
```bash
docker compose exec backend python -m app.reset_fresh        # dry run, counts only
docker compose exec backend python -m app.reset_fresh --yes  # delete
```

## Health & logs
- `GET /health` liveness · `GET /health/ready` DB + integration status
- `docker compose logs -f backend worker` (request IDs in every log line)
- Worker handles email queue, inbox sync, automations, webhooks, scans.
- Admin Logs (backend, migration 0016): owner/admin can read diagnostic
  system logs via `GET /api/v1/admin/logs` (errors/warnings/critical from
  API, worker, email, IMAP, automations, AI; deduped by fingerprint with
  occurrence counts; secrets redacted before storage). This is separate
  from the per-business audit log. Settings via
  `GET|PUT /api/v1/admin/logs/settings`: `capture_warnings` (default on),
  `retention_days` (default 90), `max_rows` (default 10000); retention
  cleanup runs on log list/settings save, throttled on writes, and in the
  worker. Run migrations before starting the new backend/worker
  (entrypoint does this); if the table is missing, capture falls back to
  stdout (`system-log-fallback ...` lines) and never breaks requests.
  Frontend Admin Logs page is a separate task — until it ships, use the
  API directly or `docker compose logs`.

## Option D — Easypanel (Compose service)

Use `docker-compose.easypanel.yml`: no Caddy, no host ports, no
Mailpit/MinIO. Easypanel terminates HTTPS and routes your domain to the
`frontend` service on internal port **5173**; frontend nginx proxies
`/api` + `/health` to `backend:8000`. Postgres/Redis/uploads use named
volumes (`pgdata`, `redisdata`, `uploads`) — they survive redeploys.

Easypanel settings:
- Service type: **Compose** → Source: **Git**
- Repository: `https://github.com/mmaaz152002-dotcom/sellwithmi-crm.git`
- Branch: `main` · Build Path: `/`
- Docker Compose File: `docker-compose.easypanel.yml`
- Enable **Create .env file** and paste the template below (fill secrets).
- Domain: add your domain, route to service `frontend`, port `5173`, HTTPS on.
- Deployment never seeds or deletes data. First run only, in the backend
  container console: `python -m app.bootstrap` (owner + businesses +
  defaults, no sample data), then log in. One-time fresh wipe of an
  existing DB: `python -m app.reset_fresh --yes` (manual only).
- Redeploys run Alembic migrations automatically on backend startup
  (entrypoint `alembic upgrade head` only — no seeding, no deletion).
  Default finance categories are lazy-seeded per business on first
  ledger/category use.

```env
DOMAIN=crm.yourdomain.com
POSTGRES_USER=crm
POSTGRES_PASSWORD=<long-random-password>
POSTGRES_DB=crm
SECRET_KEY=<48+ char random>
SEED_OWNER_EMAIL=you@yourdomain.com
SEED_OWNER_PASSWORD=<strong-unique-password>
SEED_OWNER_NAME=Your Name
EMAIL_CREDENTIAL_ENCRYPTION_KEY=<fernet-key>
EMAIL_WEBHOOK_SECRET=<32+ char random>
SMTP_HOST=
SMTP_PORT=587
SMTP_FROM=crm@yourdomain.com
OPENROUTER_API_KEY=
VAPID_PUBLIC_KEY=
VAPID_PRIVATE_KEY=
VAPID_SUBJECT=mailto:you@yourdomain.com
```

Generate secrets: `python -c "import secrets; print(secrets.token_urlsafe(48))"`;
Fernet key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Never commit real values. PWA icons are generated during the frontend
Docker build (`frontend/scripts/generate_icons.py`), nothing to upload.


## Email connections (SMTP / Amazon SES)

Configure sending in the app: All Businesses → Settings → Email/SMTP
(owner/admin). One connection (SMTP, SES SMTP, or SES API + optional IMAP)
holds credentials; identities (from-addresses) are assigned per business/
user for campaigns, inbox and transactional mail. Mark one identity as the
**system identity** for password-reset/invite mail (env `SMTP_HOST` is the
fallback). `EMAIL_CREDENTIAL_ENCRYPTION_KEY` is required in production and
must stay stable — rotating it makes stored email secrets unreadable.

Amazon SES setup:
1. Verify the domain in SES (DKIM CNAMEs + SPF include + DMARC), request
   production access (leave the sandbox), and create either SES SMTP
   credentials (provider `ses_smtp`, region auto-fills
   `email-smtp.<region>.amazonaws.com:587`) or an IAM access key with
   `ses:SendEmail` (provider `ses_api`, optional configuration set).
2. For bounce/complaint suppression, create an SNS topic, attach it to the
   SES identity/configuration set notifications (bounce + complaint +
   delivery), and subscribe `https://<your-domain>/api/v1/public/email/ses-webhook`
   (HTTPS). SNS signatures are validated; optionally set
   `SES_SNS_TOPIC_ARNS` to your topic ARN as an allowlist.
3. Use the identity DNS check in settings to verify SPF/DKIM/DMARC before
   sending. Cold outreach should use separate domains/inboxes, never the
   main domain.
