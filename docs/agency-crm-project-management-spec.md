# Agency CRM + Project Management + Finance System
## Product Specification for Coding Agent

> **Purpose:** Build an internal, multi-business CRM, sales pipeline, project management, marketing automation, subscription/revenue tracking and AI assistant system for an agency that operates multiple SaaS products and services.
>
> Initial businesses:
> - **Khutbif AI** — SaaS product
> - **Sellwithmi** — SaaS product
> - **Agency Services** — client services
> - More businesses/products must be addable without code changes.
>
> This replaces the current combination of FluentCRM + FluentBoards/project management, and adds what they do not cover well: multi-business separation, deal/product revenue, recurring revenue, per-contact finance, cold-email outreach, unified inbox, and AI.
>
> **Do not build everything at once.** Follow the MVP / Phase 2 / Phase 3 order at the end. Build the data model correctly from day one so later phases do not require a rewrite.

---

## 1. Core Concept

### 1.1 Multi-business architecture

The system has one agency account/workspace containing multiple **Businesses** (business units).

Examples:
- Khutbif AI
- Sellwithmi
- Agency Services
- Future SaaS/product/service

Every major record belongs to a Business:
- Contacts / Companies (a contact may exist in multiple businesses — see 1.3)
- Pipelines and Deals
- Products/Services and pricing plans
- Projects and Tasks
- Email campaigns, cold-email sequences, automations
- Subscriptions, invoices, payments, expenses
- Forms, landing pages, sending domains/inboxes
- Reports and dashboards

There are two levels of view:
1. **Global / Agency Dashboard** — all businesses combined: total income, MRR, pipeline, marketing activity, tasks, alerts.
2. **Per-Business Dashboard** — the same information filtered to one business.

A business switcher must be visible in the UI at all times: `All Businesses | Khutbif AI | Sellwithmi | Agency Services | + Add Business`.

### 1.2 The central data flow (most important design decision)

Do NOT merge contacts, sales and project tasks into one card type. Use separate, linked entities:

```
Contact / Company
      ↓
Deal  (card on the Sales Kanban, moves through pipeline stages)
      ↓  has line items
Deal Line Items  (product/service + plan + price + quantity + billing type)
      ↓  when Deal = Won
Project + Tasks  (cards on the Delivery/Project Kanban)
      +
Subscription and/or Invoice  (recurring and/or one-time revenue)
      ↓
Payments  →  Revenue reports (total, recurring, per contact, per business, per salesperson)
```

This gives:
- Sales Kanban = "who might buy, and for how much?"
- Project Kanban = "what work must we deliver?"
- Finance = "who actually paid, how much, and will they pay again?"

A contact can have multiple deals, multiple projects, and multiple subscriptions at the same time (e.g. a mosque on Khutbif AI Majlis plan + a one-time setup service).

### 1.3 Contacts across businesses

- A person/company is stored once globally (name, email, phone).
- Their relationship to each business is separate: lifecycle stage, tags, deals, subscriptions, consent and email status are **per business**.
- Example: Ahmed is a paying Khutbif AI customer and separately a cold lead for Sellwithmi. Unsubscribing from Sellwithmi must not unsubscribe him from Khutbif AI.
- Duplicate detection on email/phone/company domain, with a merge tool.

### 1.4 Users, roles and permissions

Roles:
- **Owner/Admin** — everything, including finance and settings.
- **Manager** — assigned businesses, team, reports; finance view configurable.
- **Sales** — contacts, deals, inbox, sequences for assigned businesses; sees own revenue.
- **Delivery/Team Member** — projects/tasks assigned to them; no finance unless granted.
- **Viewer/Finance** — read-only reports/finance.
- **Client (Phase 3, optional)** — client portal: only their project, files, invoices.

Permissions must be per-business (a user may access Khutbif AI but not Agency Services finance).
Include: invite by email, 2FA, session management, full audit log (who changed what, when).

---

## 2. Dashboards

### 2.1 Global Agency Dashboard

Date-range picker (today / 7d / 30d / month / quarter / year / custom) + compare to previous period.

KPI cards:
- Total revenue collected
- MRR (monthly recurring revenue) and ARR
- New MRR, expansion MRR, contraction MRR, churned MRR (MRR movement)
- One-time revenue
- Outstanding / overdue invoices
- Active customers, active subscriptions, churn rate
- Open pipeline value + weighted forecast
- Deals won/lost, win rate, average deal size, average sales cycle
- Revenue by business (donut/bar) and revenue trend (line)
- Top customers by revenue / LTV
- Revenue per salesperson / team member

Marketing activity panel:
- Cold emails sent, delivered, open rate, reply rate, positive-reply rate, meetings booked
- Campaigns/sequences currently running, per business
- New leads by source (cold email, form, referral, product signup, manual, import)
- Funnel: Leads → Contacted → Replied → Qualified → Proposal → Won

Operations panel:
- My tasks due today/overdue, tasks by assignee
- Projects at risk / overdue
- Alerts: payment failed, renewal in 7 days, deal stale (no activity X days), reply waiting, automation error

### 2.2 Per-Business Dashboard

Same KPIs filtered to the selected business, plus business-specific widgets:
- Khutbif AI example: active mosques/organizations, plan breakdown (Free / ILM / Majlis / Ummah), trials ending, usage-based upsell candidates.
- Sellwithmi example: active stores/users, plan breakdown, trial conversion.
- Agency Services example: active client projects, billable hours, project profitability, retainers.

Widgets must be configurable (show/hide/reorder) per user.

---

## 3. Contact & Company Management (CRM Core)

Based on FluentCRM's contact model, extended.

### 3.1 Contacts
- Fields: first/last name, email(s), phone, WhatsApp, job title, language, timezone, country/city, address, website, social links (LinkedIn etc.), avatar, owner/assignee, source, lifecycle stage (Lead / MQL / SQL / Opportunity / Customer / Churned / Partner), lead score, status per business (subscribed / unsubscribed / bounced / complained / suppressed).
- Custom fields per business: text, number, date, dropdown, multi-select, checkbox, URL, currency. Example Khutbif fields: mosque name, congregation size, khutbah language, has display/TV, current translation method.
- Lists (static groups) and Tags (flexible labels), per business.
- Dynamic segments: rule-based, auto-updating (e.g. "Khutbif contacts, country = DE, tag = mosque, no reply in 30 days, plan = Free"). Segment builder with AND/OR conditions on fields, tags, activity, deals, subscriptions, email engagement.
- Advanced filters + saved views + bulk actions (tag, assign, add to sequence, export, delete).
- Import: CSV/Excel with field mapping, duplicate handling, tag/list assignment on import. Export: CSV.
- Lead capture forms: embeddable form builder; submission creates/updates contact, applies tags, starts automation, notifies owner. Double opt-in option, honeypot/reCAPTCHA, UTM capture.
- Notes, file attachments, pinned note.
- Activity timeline (360° view): emails sent/opened/clicked/replied, calls, meetings, notes, tasks, deal stage changes, payments, subscription changes, form submissions, product events (signup, trial started), automation steps. Filterable by type.
- Contact finance tab (see Section 6).
- Contact deals/projects/tasks tabs.
- GDPR/consent: consent source + timestamp, data export for a contact, delete/anonymize contact, suppression list.

### 3.2 Companies / Organizations
- Company record: name, domain, industry, size, country, address, website, VAT/tax ID, billing details, owner, custom fields per business.
- Multiple contacts per company with roles (decision maker, imam, admin, billing contact).
- Company-level rollup: total revenue, MRR, open deals, projects, last activity.
- Auto-associate contact to company by email domain (with manual override).

### 3.3 Lead scoring
- Manual + automatic scoring rules: +points for reply, meeting booked, pricing page visit, form submit; −points for bounce, no activity 60 days.
- Score visible on contact, deal card and segment builder; automation trigger when score crosses threshold.

---

## 4. Sales Pipeline / Deals Kanban

- Multiple pipelines per business (e.g. Khutbif: "Mosque Outreach", "Inbound Trials"; Agency: "New Clients", "Upsells").
- Custom stages per pipeline, each with: name, color, win probability %, rotten/stale days.
  - Example cold-outreach pipeline: New Lead → Contacted → Replied → Interested → Demo/Call Booked → Trial → Proposal Sent → Negotiation → Won / Lost.
- Kanban view with drag & drop (desktop + touch), list/table view, and forecast view.
- Deal card shows: contact/company, avatar, value (one-time + MRR separately), products attached, owner, next activity date, days in stage, stale warning, lead score, tags, last reply snippet.
- Deal detail: line items, timeline, emails, tasks/activities, notes, files, quote/proposal status.
- Line items: pick from product/service catalog (Section 5) or custom item; quantity, unit price, discount %, setup fee, billing type (one-time / monthly / yearly / hourly), start date, trial days. Totals auto-calculate: one-time total, MRR added, first-year value.
- Lost reasons (required when marking Lost): price, no reply, competitor, not interested, bad timing, no budget, other. Reportable.
- Activities/next step: every open deal should have a next activity (call/email/task/meeting) with date; dashboard warns when missing or overdue.
- Pipeline reports: value by stage, weighted forecast by month, conversion rate stage-to-stage, average time in stage, win/loss reasons, revenue per salesperson.

---

## 5. Products & Services Catalog

Per business, a catalog the deals/subscriptions pick from:
- Product/service: name, description, SKU, type (SaaS plan / one-time service / retainer / hourly service / add-on / usage-based).
- Pricing plans/variants: e.g. Khutbif AI — Free €0, ILM €30/mo, Majlis €40/mo, Ummah €50/mo, yearly variants with discount, setup fee.
- Currency per price (EUR / HUF / USD), VAT rate, trial period, billing interval.
- Active/archived status (archived products stay on old deals/subscriptions).
- Cost field (internal): delivery cost or hours, to calculate margin/profitability.
- Changing a catalog price must NOT change existing deals/subscriptions (price snapshot on line item).

---

## 6. Contact Finance & Revenue

This is the part FluentCRM does not do properly. It is a core requirement.

### 6.1 Per-contact / per-company finance tab
- Active subscriptions (product, plan, price, interval, start, next renewal, status: trialing/active/past due/cancelled/churned)
- One-time purchases and invoices (paid / open / overdue / refunded)
- Lifetime value (LTV), total collected, MRR contributed, outstanding balance
- Payment history with method (Stripe/card/bank transfer/cash) and receipts
- Refunds, discounts/coupons applied
- Profitability (Phase 2): revenue minus logged delivery hours × internal cost

### 6.2 Subscriptions
- Create from a Won deal, manually, or via integration/webhook (Stripe, product signup).
- Lifecycle: trial → active → past due → cancelled → churned; pause/resume; upgrade/downgrade (proration note); cancel reason.
- Renewal reminders to customer and owner; failed-payment (dunning) automation.
- MRR calculations must handle monthly/yearly normalization, trials (€0 until conversion), discounts, and multi-currency conversion with stored exchange-rate snapshot. Base reporting currency configurable (EUR recommended), with HUF/USD display.

### 6.3 Invoices & payments
- MVP: record invoices/payments manually or via Stripe; invoice number, dates, line items, VAT, status, PDF generation, send by email, payment link.
- Phase 2 integration: Hungarian invoicing (Számlázz.hu or Billingo) and/or Stripe Billing; bank transfer matching.
- Expenses per business (tools, ads, domains, freelancers) so dashboard can show **profit**, not only revenue. Simple expense entry + recurring expenses.

### 6.4 Revenue reports
- Total revenue, recurring vs one-time, by business, by product/plan, by contact/company, by salesperson, by source/campaign (attribution: which cold-email sequence produced this customer?).
- MRR movement waterfall, churn (logo + revenue), NRR/GRR, ARPU, LTV, trial-to-paid conversion.
- Forecast: weighted pipeline + scheduled renewals = expected revenue next 30/60/90 days.
- Export CSV/PDF; scheduled email report (weekly summary to owner).

---

## 7. Cold Email Outreach (separate from newsletter)

Cold outreach has different deliverability and compliance needs than marketing email. Build it as its own module.

- **Sending accounts/domains:** multiple sending inboxes per business, on separate outreach domains (never the main product domain). Per-inbox daily limit, sending window (days/hours/timezone), warmup status note, SPF/DKIM/DMARC check display.
- **Sequences:** multi-step (email 1 → wait 3 days → follow-up → wait 4 days → breakup), each step with subject/body, A/B variants, stop-on-reply, stop-on-bounce/unsubscribe, stop when deal moves stage.
- **Personalization:** variables ({{first_name}}, {{mosque_name}}, {{city}}, custom fields), fallback values, spintax, AI-generated first line / full draft per contact with human approval mode.
- **Sending engine:** queue with throttling, inbox rotation, random delays, plain-text-friendly templates, open/click tracking toggles (tracking off option for deliverability), unsubscribe link + suppression enforcement, bounce handling, spam-complaint handling.
- **Reply detection & unified inbox:** replies land in a shared inbox per business; thread view; AI reply classification (Interested / Question / Not interested / Wrong person / Out of office / Unsubscribe / Referral); suggested reply draft; one-click actions: move deal stage, create task, book meeting, add tag, start/stop sequence.
- **Outreach analytics:** per sequence/step/inbox/domain: sent, delivered, bounce %, open %, reply %, positive reply %, meetings, deals created, revenue attributed. Domain/inbox health warnings.
- **Lead lists for outreach:** import with verification status field (valid/risky/invalid), deduplication against existing customers/suppression so you never cold-email an existing customer.
- Compliance basics: physical address/footer where required, opt-out honored instantly across the business, suppression list shared across sequences.

## 8. Email Marketing (newsletter/campaigns, FluentCRM-style)

- Block-based email builder, saved templates, personalization SmartCodes/variables, dynamic content by tag/segment (Phase 2).
- Campaigns: broadcast to list/tag/segment with exclusions, schedule, timezone-aware sending, A/B subject test, resend to non-openers.
- Email sequences/drip for onboarding and nurture (distinct from cold sequences: opted-in contacts only).
- Campaign reports: delivered, opens, clicks, unsubscribes, bounces, revenue attributed.
- Preference center + unsubscribe page per business, double opt-in.
- Sending via SMTP / Amazon SES / Resend / similar provider, per business; deliverability settings and bounce/complaint webhooks.

---

## 9. Project & Task Management (FluentBoards-style, extended)

- Projects belong to a business and optionally to a contact/company and a deal. Created manually, from template, or automatically when a deal is Won.
- Boards with custom stages; views: **Kanban, List, Table, Calendar** (MVP) and Gantt with dependencies (Phase 2).
- Tasks: title, description (rich text), assignees (multiple), watchers, priority, labels, due/start dates, estimated hours, checklist/subtasks (with groups), attachments, comments with @mentions, custom fields, recurring tasks, task templates, dependencies (blocked by), activity log.
- My Tasks view: everything assigned to me across all businesses/projects, grouped by due date; mentions inbox.
- Time tracking: start/stop timer + manual log, billable vs non-billable, hourly rate per user/project, timesheet report, hours vs estimate, project profitability (revenue − time cost).
- Project templates: e.g. "Khutbif mosque onboarding", "Sellwithmi store setup", "WordPress website delivery" — stages, tasks, assignees, due-date offsets, automation hooks.
- Files: per project/task/contact, with storage limits and preview.
- Client-facing sharing (Phase 3): read-only project link or client portal login, client comments/approvals.
- Reports: tasks completed, overdue, workload per person, time per project/client/business, roadmap view.

---

## 10. Automations (visual workflow builder)

FluentCRM funnels + cross-module actions. This is where CRM + projects + finance connect.

- Visual canvas: **Trigger → Conditions/Branches → Actions → Delays → Goals/Exit**.
- Triggers: contact created, form submitted, tag added/removed, list/segment joined, email opened/clicked/replied, sequence reply classified, deal created/stage changed/won/lost, task created/completed/overdue, subscription started/trial ending/renewed/payment failed/cancelled, invoice overdue, product event via webhook (Khutbif signup, Sellwithmi store created), date-based (X days before renewal), manual button, incoming webhook, schedule.
- Conditions: business, tags, fields, lead score, plan, deal value, activity history, if/else branches, A/B split.
- Actions: send email (campaign/sequence/1-to-1), add/remove tag/list, move deal stage, create deal/task/project, assign owner, create subscription/invoice, send internal notification (in-app/push/email), send WhatsApp/SMS (Phase 2/3), call webhook, update field, wait/delay, exit automation, AI step (classify/summarize/draft — Phase 2).
- Automation templates for this agency (ship pre-built):
  1. Cold reply = Interested → move deal to Interested, create follow-up task today, notify owner, stop sequence.
  2. No reply after sequence → move to Nurture segment, re-engage in 90 days.
  3. Deal Won → create onboarding project from template, create subscription, send welcome email, notify team.
  4. Trial ending in 3 days → email + task for owner.
  5. Payment failed → dunning emails day 0/3/7, task, mark subscription past due.
  6. Renewal in 30 days (yearly) → reminder email + deal for renewal/upsell.
  7. Customer inactive/churn risk → alert owner, win-back sequence.
  8. New form lead → assign owner round-robin, welcome email, create deal in Inbound pipeline.
- Automation log per contact (which step, when, result), error handling with retry, pause/resume, version note. Test mode: run on a test contact before activating.

---

## 11. AI Features (practical, not a gimmick chatbot)

AI must have access to CRM data through tools/functions, respect permissions, and require human approval before sending anything externally.

1. **AI Copilot (chat + Cmd+K):** "Show Khutbif deals stale > 14 days", "Which customers churned this quarter and why?", "Draft a follow-up to mosques in Germany who replied positively", "Create tasks for onboarding Ahmed's mosque". Answers with data + proposed actions; user confirms before writes/sends.
2. **Reply classification + suggested replies** in the unified inbox (Section 7).
3. **Cold-email personalization:** research-based first lines and full drafts per contact/business, tone settings per business, approval queue.
4. **Lead enrichment & ICP scoring:** from website/domain/notes, fill fields (organization type, size, language, location), score fit per business, explain the score.
5. **Contact/company summary:** one-paragraph brief before a call: history, revenue, open deals, last interaction, suggested next step.
6. **Next-best-action:** daily AI briefing — who to follow up, which deals are at risk, which trials need attention, suggested message for each.
7. **Meeting/call notes → actions:** paste or record notes; AI extracts summary, decisions, tasks, deal updates (with confirmation).
8. **Automation builder from prompt:** "When a Khutbif trial ends without payment, email them and create a task" → generates the workflow draft for review.
9. **Forecast & churn-risk insights:** explain MRR movement, flag at-risk subscriptions with reasons.
10. **Task breakdown:** turn a project goal into stages/tasks/subtasks with estimates.

Guardrails: AI usage/cost log per business, model/provider configurable (bring your own API key), no external send without approval (configurable per automation), audit log of AI actions, PII never sent to AI beyond what the task needs.

---

## 12. Inbox, Calendar & Communication

- Unified inbox: cold-email replies, campaign replies, 1-to-1 emails, (Phase 2/3: WhatsApp, Instagram/Facebook messages, website chat).
- Send/receive 1-to-1 email from connected mailbox (Gmail/Outlook/SMTP-IMAP) logged automatically on the contact timeline.
- Email templates/snippets with variables; scheduled send; reminders if no reply in X days.
- Calendar: connect Google Calendar; book meetings from deal/contact; booking link page per user/business (like Calendly) with availability, reminders, auto-create deal/task on booking.
- Calls: log call outcome + notes quickly (mobile-friendly); click-to-call link; recording integration Phase 3.
- Internal notifications: in-app, email digest, PWA push. Notification preferences per user.

## 13. Integrations & API

MVP:
- Stripe (payments, subscriptions, webhooks) — or manual payment recording if Stripe is not used for a business.
- Email sending provider (SES/Resend/SMTP) + mailbox connection for replies.
- Google Calendar.
- Webhooks in/out + REST API with API keys (so Khutbif AI and Sellwithmi can push signup/trial/payment/usage events, and n8n/Zapier/Make can connect).
- CSV import/export everywhere it matters.
- Migration importers: FluentCRM contacts/tags/lists and FluentBoards boards/tasks (CSV at minimum).

Phase 2/3:
- Számlázz.hu / Billingo invoicing, Wise/bank feeds.
- WhatsApp Business, Meta (Facebook/Instagram) lead ads + messages.
- WordPress/WooCommerce events, Fluent Forms.
- MCP server so AI agents (e.g. Codex/Muse) can query and update the CRM with permission — FluentCRM/Boards now ship MCP; matching it makes the system agent-friendly.
- Zapier/Make native app.

## 14. UI / UX Requirements ("very slick")

- Modern SaaS UI: clean, fast, keyboard-first. Reference quality: Linear / Attio / HubSpot, not WordPress admin.
- Dark + light mode; business accent color per business so you always know where you are.
- **Command palette (Cmd/Ctrl+K):** search contacts, deals, tasks, actions ("new deal", "add contact", "go to Khutbif dashboard").
- Global search across everything, with filters.
- Drag & drop Kanban that is smooth on touch; inline editing; bulk select/actions; saved views/filters per user.
- Right-side detail drawer for contact/deal/task without losing the board/list context.
- Empty states with one-click templates/sample data; onboarding checklist per business.
- Fast: optimistic UI updates, pagination/virtualized lists for large contact lists, skeleton loaders.
- Accessibility: keyboard navigation, focus states, sufficient contrast.

## 15. PWA & Mobile

- Installable PWA (manifest, icons, splash), works on iOS/Android home screen.
- Responsive: mobile bottom navigation (Dashboard, Inbox, Pipeline, Tasks, More), swipe actions on cards, quick-add button.
- Push notifications (deal reply received, task due, payment failed).
- Offline: cache dashboards/lists for reading; queue simple actions (complete task, add note, move deal) and sync when back online. Show sync status.
- Camera/file upload from phone to contact/task (e.g. photo of a signed agreement).

## 16. Technical & Data Requirements

- Suggested stack (coding agent may propose, but keep it mainstream): TypeScript, Next.js/React, PostgreSQL, Prisma or equivalent ORM, Redis + job queue for email/automations, object storage for files, hosted on a VPS/cloud with Docker. Auth with email/password + Google login + 2FA.
- Core entities: User, Business, BusinessMember(role), Contact, Company, ContactBusiness (per-business status/tags/lifecycle), Tag, List, Segment, CustomField/Value, Pipeline, Stage, Deal, DealLineItem, Product, PricePlan, Project, BoardStage, Task, Subtask, TimeEntry, Subscription, Invoice, InvoiceLineItem, Payment, Expense, Campaign, Sequence, SequenceStep, SendingAccount, EmailMessage, InboxThread, Automation, AutomationRun, Form, Activity/TimelineEvent, Note, File, Notification, AuditLog, ApiKey, Webhook.
- Every business-owned entity carries `business_id`; enforce isolation in every query. Money stored as integer minor units + currency; exchange-rate snapshot on transactions.
- Background jobs: email sending/throttling, automation delays, reply polling/webhooks, report generation, renewal/dunning checks, AI tasks. Job dashboard + failure alerts.
- Backups: automated daily DB backup + restore test; data export (full workspace export) so the agency owns its data.
- Security: hashed passwords, rate limiting, audit log, permission checks server-side, secrets in env/vault, GDPR export/delete per contact.
- Seed data: create Khutbif AI (plans Free/ILM/Majlis/Ummah), Sellwithmi, Agency Services with example pipelines, stages, products, automation templates and sample contacts so the UI can be evaluated immediately.

---

## 17. Build Order

### MVP (Phase 1) — sell and deliver with it
1. Auth, users/roles, businesses + business switcher.
2. Contacts/companies, tags, lists, custom fields, CSV import, timeline, notes.
3. Products/plans catalog.
4. Pipelines/deals Kanban with line items, won/lost + reasons.
5. Subscriptions + manual/Stripe payments + invoices (basic PDF) + expenses.
6. Global + per-business dashboards: revenue, MRR, pipeline, top customers, revenue per person.
7. Projects/tasks Kanban + list, assignees, due dates, comments, subtasks, templates, My Tasks.
8. Cold-email sequences + sending accounts + reply inbox + basic classification (manual tagging OK, AI in Phase 2 if needed) + stop-on-reply.
9. Email campaigns to segments (basic builder + templates).
10. Automations: trigger/condition/action/delay with the 8 templates in Section 10 (visual builder can start simple/list-based if canvas is too much for MVP, but data model must support branches).
11. PWA installable + responsive mobile + push notifications.
12. Global search + Cmd+K, dark/light mode.

### Phase 2 — make it smart
- AI copilot, reply classification + suggested replies, AI personalization, lead scoring/enrichment, daily briefing, meeting-notes-to-tasks.
- Dynamic segments, A/B testing, advanced reports/forecasting, time tracking + profitability, calendar/table/Gantt views, booking links, Google Calendar + mailbox sync.
- Számlázz.hu/Billingo, WhatsApp, MCP server, client portal (read-only).

### Phase 3 — scale
- Omnichannel inbox (WhatsApp/Instagram/Facebook/chat), call recording/transcription, advanced AI automation builder, multi-currency advanced, public roadmap/feedback, affiliate/partner tracking, white-label if ever sold as a product.

## 18. Acceptance Tests (examples the coding agent must pass)

1. Create business "Khutbif AI" with plans Free/€30/€40/€50; import 100 mosque contacts from CSV with tags; duplicates are detected.
2. Send a 3-step cold sequence from 2 inboxes with daily limits; a reply stops the sequence, appears in inbox, and (via automation) moves the deal to "Replied" and creates a task.
3. Open a deal, attach "Majlis €40/mo + Setup €99 one-time"; card shows €99 + €40 MRR; mark Won → project created from onboarding template + subscription created + welcome email queued.
4. Global dashboard MRR increases by €40, one-time revenue by €99; Khutbif dashboard shows it, Sellwithmi dashboard does not.
5. Contact finance tab shows LTV, active subscription, next renewal; a failed payment marks it past due and starts dunning automation.
6. Revenue per salesperson and per contact reports match the underlying payments; yearly plan €480 counts as €40 MRR.
7. On a phone, install the PWA, receive a push for a new reply, drag a deal to a new stage, complete a task offline and see it sync later.
8. A team member without finance permission cannot see revenue anywhere, including via API/search/AI.

## 19. Open Decisions (owner to confirm before/at build start)

1. Base reporting currency: EUR (assumed) or HUF?
2. Payments: Stripe for both SaaS products? Bank transfer for agency clients? Invoicing via Számlázz.hu/Billingo or built-in PDF only?
3. Cold-email sending: own SMTP/SES/Resend + how many outreach domains/inboxes? Any existing tool (Instantly/Smartlead) to replace or integrate?
4. Team size now and in 12 months; who needs finance access?
5. Migrate existing FluentCRM contacts/FluentBoards tasks, or start clean with CSV import?
6. WhatsApp needed in MVP or Phase 2? (Relevant for mosque/client communication.)
7. Client portal needed, or internal only?
8. Hosting preference and monthly budget for email/AI API costs.

---

*Sources for Fluent feature parity: FluentCRM (contacts with lists/tags/custom fields, campaigns, visual automation funnels, sequences, dynamic segments, A/B testing, revenue reports) and FluentBoards (Kanban/List/Table/Calendar/Gantt, subtasks, custom fields, recurring tasks, time tracking, templates, reports, CRM contact linking). Everything beyond that — multi-business finance, deal line items, MRR, cold-email engine, unified reply inbox, AI copilot, PWA — is the added value of this system.*
