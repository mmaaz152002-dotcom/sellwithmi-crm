# Launch Checklist

## Before real data
- [ ] Strong unique `SECRET_KEY`, `POSTGRES_PASSWORD`, seed owner password in `.env` (never committed)
- [ ] Production: `ENVIRONMENT=production`, `COOKIE_SECURE=true`, HTTPS domain working (Caddy)
- [ ] Owner password changed after first login; 2FA enabled (Settings → Security); recovery codes saved
- [ ] No sample data exists (deployment never seeds); if resetting an old DB, `python -m app.reset_fresh --yes` run manually once
- [ ] Team invited with least-privilege roles; finance access only where needed
- [ ] Backup scheduled + one restore tested; `.env` backed up securely

## Email (cold outreach + campaigns)
- [ ] Outreach domains bought (separate from main domain), inboxes created
- [ ] SPF, DKIM, DMARC records set per domain (Email → Domains checklist shows status)
- [ ] Sending accounts added (SMTP), test send received; IMAP mailboxes added, Sync now works
- [ ] `EMAIL_CREDENTIAL_ENCRYPTION_KEY` + `EMAIL_WEBHOOK_SECRET` set; `PUBLIC_BASE_URL` = public HTTPS URL
- [ ] Warmup: start low daily caps, ramp slowly; sequences exclude customers; suppression respected
- [ ] Unsubscribe link tested end-to-end; bounce webhook configured at provider if available

## AI
- [ ] `OPENROUTER_API_KEY` in backend `.env` only; per-business budget cap set (Settings → AI)
- [ ] Test: reply classification, suggested reply, rejection summary with real lost deals

## API / integrations
- [ ] Per-business API keys created in Settings (shown once, stored in your apps' env)
- [ ] Khutbif/Sellwithmi contact sync tested (bulk upsert, no duplicates on re-sync)
- [ ] Outgoing webhook receivers verify `X-CRM-Signature`

## PWA / notifications
- [ ] VAPID keys generated + set; push enabled per device (HTTPS required)
- [ ] App installed on phone (Install prompt), notifications arrive

## Data migration
- [ ] FluentCRM contacts exported → Contacts → Import → FluentCRM preset (check tags/lists/consent)
- [ ] FluentBoards export → Projects → Import FluentBoards CSV
- [ ] Spot-check counts, Hungarian accents, duplicates after import

## Known limitations / Phase 15 backlog
- Stripe checkout/webhooks not built (payments recorded manually; external IDs ready)
- Hungarian invoicing (Számlázz.hu/Billingo) not integrated; built-in invoice PDF only
- WhatsApp/omnichannel, client portal, Gantt, MCP server, Google Calendar sync: Phase 15
- SES/Resend adapters not built (SMTP/IMAP only); IMAP polling, no IDLE
- Attachments on local disk/volume (S3/MinIO adapter later); queue/rate-limit DB/in-memory (Redis later)
- Drag-and-drop is mouse-based; stage/status selects are the touch/keyboard path
