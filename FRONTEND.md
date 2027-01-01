# FRONTEND.md — Frontend & UI/UX Standards

> Read this file before any frontend task. Update it in the same commit whenever
> frontend rules, tokens, or component conventions change. Backend tasks use
> `BACKEND.md`; tasks touching both use both files. Overall status lives in `AGENTS.md`.
>
> App: multi-business agency CRM + project management (Khutbif AI, Sellwithmi,
> Agency Services, more later). Stack: React + TypeScript (.tsx) + Vite + Tailwind,
> TanStack Query, React Router, dnd-kit, Lucide icons, Recharts/ECharts.
> Approved visual reference: the 4 UI mockup images (agency dashboard, pipeline
> Kanban, contact finance, cold-email inbox). Match them; do not redesign.

## 1. Principles

- Premium, clean, fast CRM — an application, not a marketing website.
- Consistency > creativity. Usability > decoration. Clarity > visual complexity.
- 80–90% neutral surfaces; green is an accent for primary actions, active nav,
  positive metrics, focus and selection — not decoration.
- No gradients, neon, glassmorphism, heavy shadows, oversized headings,
  decorative illustrations, emoji icons, or fake data/analytics.
- Every visible control must work. No placeholder buttons or fake success states.
- Reuse existing components; inspect before creating. One design system for all modules.

## 2. Color tokens (single source of truth)

Define once as CSS variables + Tailwind theme. Never hard-code hex in components.

| Token | Value | Token | Value |
|---|---|---|---|
| BRAND_PRIMARY | #00B14F | BACKGROUND | #F7F7F7 |
| BRAND_PRIMARY_HOVER | #009544 | SURFACE | #FFFFFF |
| BRAND_PRIMARY_ACTIVE | #007A38 | SURFACE_MUTED | #F0F2F1 |
| BRAND_PRIMARY_SUBTLE | #E3FAF5 | SURFACE_HOVER | #F7FAF8 |
| BRAND_PRIMARY_FOREGROUND | #FFFFFF | BORDER | #E5E7EB |
| BRAND_SECONDARY | #2E2E2E | BORDER_STRONG | #C9C9C9 |
| BRAND_SECONDARY_HOVER | #1F1F1F | TEXT_PRIMARY | #2E2E2E |
| BRAND_SECONDARY_SUBTLE | #F0F0F0 | TEXT_SECONDARY | #555555 |
| BRAND_SECONDARY_FOREGROUND | #FFFFFF | TEXT_MUTED | #777777 |
| SIDEBAR_BACKGROUND | #2E2E2E | TEXT_LINK | #007A38 |
| SIDEBAR_FOREGROUND | #E8E8E8 | FOCUS_RING | #00B14F |
| SIDEBAR_MUTED | #A3A3A3 | SUCCESS / SUBTLE | #00B14F / #E3FAF5 |
| SIDEBAR_ACTIVE_BACKGROUND | #00B14F | WARNING / SUBTLE | #D97706 / #FEF3C7 |
| SIDEBAR_ACTIVE_FOREGROUND | #FFFFFF | DANGER / SUBTLE | #DC2626 / #FEE2E2 |
| SIDEBAR_HOVER_BACKGROUND | #3D3D3D | INFO / SUBTLE | #2563EB / #DBEAFE |

- Charts: `#00B14F, #2E2E2E, #7ED3B2, #F59E0B, #8B5CF6, #3B82F6` in that order.
- Pipeline stages: New #9CA3AF, Contacted #3B82F6, Replied #06B6D4,
  Interested #F59E0B, Demo #8B5CF6, Trial #14B8A6, Won #00B14F, Lost #DC2626.
  Custom stages pick from a controlled palette, never random colors.
- White text on BRAND_PRIMARY only for bold button-size text; small green text
  on white uses TEXT_LINK. Status is never communicated by color alone.
- Dark mode only if requested; define tokens then, don't improvise per component.

## 3. Typography, spacing, shape

- Font: Inter (self-hosted, Hungarian accents), fallback system-ui, sans-serif.
- Scale: page heading 26/600, section 18/600, card heading 15/600, KPI 30/600,
  body 14/400, button/nav 14/500, table 13/400, table header 12/600,
  label 13/500, secondary 13/400, caption/badge 12/500. Sentence case.
- Tabular numerals for money/stats; numeric table columns right-aligned.
- Spacing: 4px system only (4, 8, 12, 16, 20, 24, 32, 40, 48, 64).
  Card padding 20 (compact 16), card gap 16, page padding 24 desktop / 16 mobile,
  form field gap 16, label-to-input 6.
- Radius (matches approved mockups, kept disciplined): cards/modals 16–20px,
  inputs/buttons/nav 10–12px, dropdowns/popovers 12px, badges/tags/primary CTA
  pill (999px), avatars 50%. Not everything pill-shaped; no inconsistent radii.
- Borders 1px; shadows only for elevation: small `0 1px 2px rgba(15,23,42,.05)`,
  medium `0 4px 12px rgba(15,23,42,.08)`, large `0 12px 32px rgba(15,23,42,.12)`.
- Icons: Lucide only, stroke ~1.75–2; sizes 14 inline, 16 button/table,
  18 sidebar, 20 standard, 32 empty state. Same icon = same action everywhere.
  Icon-only buttons need accessible label + tooltip.

## 4. Layout

- Sidebar: charcoal, 240px expanded / 64px collapsed (tooltips), logo +
  business switcher at top, grouped nav, settings/account at bottom.
  Nav is context/permission-filtered per the navigation matrix at the end
  of this file (grouped Overview/Sales/Marketing/Operations/Money/System;
  no Reports item). Active item: green background, white text.
  Business switcher shows All Businesses / Khutbif AI / Sellwithmi / Agency
  Services / + Add; switching business clears tenant-scoped cache (see §9).
- Top bar 56px: page title/breadcrumbs left; Cmd+K global search, notifications,
  primary action, account right. Don't duplicate sidebar nav.
- Content: title left, main action right; full width for data views (tables,
  Kanban, inbox), comfortable max-width for forms/settings. No nested-card piles,
  no accidental horizontal page scroll.
- Mobile/PWA: bottom nav (visible items by priority + More), quick-add,
  swipe actions where natural, touch targets ~44px, installable, push-ready,
  offline read cache + queued actions with sync status.

## 5. Components

- Buttons: heights 32/36/44, padding 12/16/20. Variants: primary (green),
  secondary (charcoal or white+border), ghost, destructive (red, rare).
  One dominant primary action per section. Clear labels ("Create contact",
  "Save changes"). Loading state preserves width; prevent duplicate submits;
  hover/active/focus-visible/disabled always defined.
- Forms: input height 36 (large 44), padding 12, visible labels always
  (placeholder is never the label), required marked, errors under the field,
  preserve input on failure, correct input types/autocomplete, searchable
  selects for long lists, warn on unsaved changes, keyboard-friendly.
  Frontend validation is UX only, never a security boundary.
- Cards/KPI: neutral surface, compact heading, value first, comparison/context,
  small chart only if useful. No different color per metric, no nested cards,
  no invented trends.
- Tables: header 40px, row 48 (compact 36), cell padding 12, subtle hover,
  sorting/filtering, server pagination + total count, bulk select with visible
  count/actions, overflow menu for secondary actions, sticky header, truncate
  long values with reveal, virtualize large lists, preserve filters on back-nav.
- Badges: 12/500, height 22–24, padding 8, pill, muted bg + strong text.
  Active/won green, pending amber, failed/lost/overdue red, in-progress blue,
  draft/archived neutral. Same status = same color everywhere.
- Modals 400/480/640/800px, radius 16, padding 24, max-height 90dvh, internal
  scroll; drawers 480 (large 640, full-width mobile) for record detail/edit;
  dropdowns min-width 180, item 32–36. No modal-in-modal. Focus trap, Escape
  where safe, restore focus, accessible primitives.

## 6. CRM screens (app-specific)

- Dashboard: global + per-business; KPI cards (revenue, MRR, pipeline,
  outstanding), revenue chart, revenue-by-business, cold-email activity,
  Needs Attention, AI Briefing. **Funnel chart is required:** per pipeline,
  each stage shows deal/contact count, conversion % to next, lost exits,
  avg days, MRR; clicking a stage opens that stage's deals. Lost-reason panel
  with AI summary (numbers from API, AI text clearly labeled). Implemented
  Phase 6: period picker (7/30/90/365d/custom), funnel bands are buttons that
  open the board filtered to that stage (?pipeline_id=&stage_id=), with CSV
  export; Dashboard Insights is the single analytics home (see matrix
  section). Per-business
  funnel hero: see "Per-business dashboard funnel" below.
- Contacts/companies: name, company, email/phone, owner, tags, lifecycle,
  lead score first; profile tabs Overview / Finance / Deals / Projects /
  Timeline / Notes. Finance tab: LTV, MRR, outstanding, subscriptions,
  payments (match mockup). Don't show every field at once.
- Pipeline Kanban: multiple pipelines per business; columns ~280px, gap 12;
  header shows stage name, count, MRR + one-time totals; cards concise
  (company, contact, product/price pills, owner, next follow-up, lead score,
  reply badge). Add/rename/reorder/delete stages in UI (delete asks where
  deals move). Drag-and-drop with clear drop targets, revert on failure,
  keyboard alternative, permission-checked. Lost/delete requires reason modal.
- Email (Phase 7, implemented): `/email` page, single-business only (All
  Businesses shows a select-a-business state); tabs Campaigns / Cold sequences /
  Templates / Sending accounts / Domains / Suppression / Analytics. Editors use
  variable insert chips + spintax hint; preview renders backend-sanitized HTML
  in a sandboxed iframe (never `dangerouslySetInnerHTML`). Account passwords
  are write-only in UI (blank = keep current). Audience count is checked
  against the API before sending; stats/queue come from the API, never invented.
- Inbox (Phase 8, implemented): 3-pane thread list + reading pane + actions
  panel (match mockup 04); filters All/Interested/Questions/Not interested/
  Unread/Needs reply/Mine/Archived, classification pills, assign/snooze/
  archive/star/labels, internal notes, reply/forward/compose with templates,
  sending-account picker and scheduled send; one-click move-stage/create
  deal/next-action/tag/list/start-stop sequence/mark won-lost (exit reason)/
  suppress-unsubscribe; mailbox settings + sync now; unread badge in nav and
  notifications bell. AI panel shows heuristic classification and clearly
  AI panel: classification+confidence, AI classify, tone picker, suggested reply generate/regenerate/insert into composer (human edits/sends).
  **Never render unsanitized email HTML**: backend-sanitized HTML only, in a
  sandboxed iframe. Mobile collapses list -> thread with back button.
- Projects/tasks: Kanban/List/Table/Calendar, My Tasks, assignees, due dates,
  priority, subtasks, comments/@mentions, time tracking. Same card/badge rules.
- Automations: node/list builder, trigger→condition→action→delay, run log,
  test mode, pause/resume; errors visible, never silently swallowed.
- Settings: grouped by category (business, team/roles, email accounts,
  API keys/webhooks, AI/OpenRouter model settings, billing), destructive
  actions clearly separated, unsaved-changes indicator.
- Timeline: chronological, consistent icons, actor + action + timestamp,
  system events visually secondary.

## 7. Charts

Simple and readable; brand green first series; consistent color per metric;
subtle grid, 12px axis labels, tooltips with units/period; bar for comparison,
line for trend, funnel for pipeline stages, donut only for few categories.
No 3D, gradients, distorted scales, or fabricated data. Text alternative for
key chart data.

## 8. States, feedback, motion

- Every data component: loading skeleton matching final layout (no layout
  shift), empty (why + next action; distinguish no-data vs no-results),
  error (actionable, retry, preserve input, no stack traces, distinguish
  network/validation/permission), success (only after server confirmation).
- Toasts bottom-right, ~360px, semantic icon/color, success auto-dismiss ~4s,
  errors persist longer, dedupe, screen-reader accessible.
- Motion: 100ms fast / 150ms standard / 200ms overlay, ease-out, opacity/
  transform only, respect prefers-reduced-motion. No bounce, parallax,
  floating decoration, or page-load animation storms.

## 9. Code, state, API, security, performance

- React function components + strict TypeScript; no `any` without justification;
  never suppress TS errors to pass a build. Composition over inheritance;
  SOLID/DRY/KISS; small focused components; descriptive names; no dead code.
- Tailwind consistently; arbitrary values only with justification; no inline
  styles except dynamic values; centralized variants; no new UI library
  without justification; check existing components before creating new ones.
- Server state via TanStack Query through one typed API client; never scatter
  raw requests. Separate server state from UI state; don't duplicate server
  data in global state; derive instead of storing. Cancel/ignore stale
  requests; invalidate after mutations; **clear tenant cache on business
  switch and sensitive cache on logout.** Optimistic updates only with safe
  rollback; never for irreversible/security actions. Search debounce 300ms;
  filters/pagination in URL where useful; no needless polling; never fabricate
  API responses or hide missing backend features.
- Security: no API keys/secrets in frontend (OpenRouter key is backend-only;
  Vite env vars are public). Follow backend auth/CSRF; permission checks in UI
  are UX only. No untrusted HTML; avoid `dangerouslySetInnerHTML` (sanitize
  if unavoidable, esp. email). Validate external URLs/protocols; no unsafe
  redirects; no sensitive data in console logs, localStorage, or URLs.
- Performance: lazy-load heavy routes, split bundles, paginate/virtualize
  large lists, optimize assets, avoid needless re-renders (memoize only when
  it measurably helps), prevent layout shift, measure before optimizing.
- i18n/format: Hungarian accents supported; Intl APIs for date/number/currency;
  currency from the value itself (EUR/HUF/USD per business); user timezone for
  display; long translated text must not break layout; consistent terminology.

## 10. Responsive & accessibility

- Breakpoints: <640 mobile, 640, 768, 1024, 1280, 1536. Desktop-first for
  productivity, fully usable mobile/PWA. Test 360/768/1024/1280/1440/1920 + zoom.
- WCAG 2.2 AA target: 4.5:1 normal text, 3:1 large text/UI boundaries,
  semantic HTML, heading hierarchy, native controls, accessible names,
  visible focus, logical tab order, label/error association, ARIA only where
  native HTML is insufficient, keyboard support for dialogs/menus/Kanban
  alternative, reduced-motion respected.

Automations (Phase 9 + visual builder Phase A): /automations is
single-business only (business switcher prompt in All view). Tabs:
Automations list (trigger/steps/stats, status badge, publish/pause, clone,
delete with confirm), Template gallery (7 templates; clone opens the canvas
as draft, never auto-active), Run history (expandable step logs). Builder is
a full-screen React Flow canvas (@xyflow/react pinned exact in
package.json/lockfile; components/AutomationCanvas.tsx over pure
lib/automationGraph.ts steps<->graph conversion — steps JSON stays the
storage/execution format, round-trip lossless incl. unknown config keys,
covered by scripts/automation-graph.test.mjs via `npm run test:graph`):
dotted background, pan/zoom, minimap, fit-view, top-down auto-layout,
trigger node, entry-condition gate, color-coded step cards (icon/title/
summary), branch Yes-green/No-red columns merging back, "+" insert palette
on every connector. Click a node for the config drawer with real form
fields per type (tag/list picker with inline create, shared-template picker
+ preview or custom email, pipeline/stage, sequence, owner/assignee,
custom field, wait presets+duration, condition rows match all/any, webhook,
AI) — no raw JSON anywhere; trigger drawer holds trigger config pickers,
entry conditions, re-entry/cooldown, webhook secret (shown once/regenerate).
Drag reorders within a column (move up/down buttons too), duplicate/delete,
undo/redo (Ctrl+Z/Y), debounced autosave draft with status indicator
(autosave never changes publish status; pause always allowed first),
Publish runs server validation and pins errors to nodes. Old form builder
removed. Test/enroll panel: contact picker, dry-run (would-do steps, no
side effects) vs real enroll, inline step results. Process-due / run-scans
buttons show raw result. Contact profile overview has enroll/dry-run card.
AI step classify/summarize/draft (Phase 11).

Projects (Phase 10): /projects tabs Projects / My Tasks / Calendar /
Templates. All-Businesses shows project cards + My Tasks + calendar
aggregated across accessible businesses; creating and templates require a
single selected business. Project cards show progress bar, budget/time,
due, overdue count, members. Project detail: profitability strip (money
only with finance access, honest note otherwise), status select, board
Kanban (HTML5 drag-drop + stage select alternative in task drawer status),
list view, stage manager (add/rename/reorder/delete with move-target).
Task drawer: edit fields, assignees from members, timer start/stop +
manual minutes + entries, checklist, subtasks, blocked-by dependencies,
attachments upload/download/delete, comments with @email mentions,
recurring, labels. Running-timer pill in page header. Calendar is a
month grid of due dates (Mon-first). Deal drawer has Create project from
deal; contact profile Projects tab lists linked projects/tasks; dashboard
Tasks widget shows due/overdue/open counts + next tasks.

## 11. Agent rules & definition of done

- Read this file (+ `AGENTS.md`, and `BACKEND.md` if backend is touched) before
  frontend work; update it when rules/tokens/components change.
- Never change palette, typography, or visual identity independently; never
  search for external UI inspiration unless asked; don't redesign unrelated
  pages; check shared-component usages before modifying them.
- Don't invent endpoints/fields — verify API contracts. Don't hide backend
  failures behind fake success. Report assumptions/limitations honestly.
  Never claim checks passed unless actually run.
- Done means: existing components reused; tokens/typography/spacing/radius/
  sizes consistent; loading/empty/error/success states done; all interactions
  work; forms validated + duplicate-submit guarded; responsive + keyboard +
  accessibility verified; tenant state isolated; sensitive data protected;
  no needless dependencies/duplication; TypeScript, lint, tests and production
  build actually executed; limitations reported.

Consistency > creativity. Usability > decoration. Every page must feel like the
same application: fast, organized, predictable, refined, trustworthy.

AI (Phase 11): shared components/Ai.tsx — dashboard AI Briefing card +
AI rejection summary card (in Dashboard Insights) with business picker in All view,
generate/regenerate, cached state, validated counts note; inbox AI panel
(classify, confidence, tone, suggested reply insert/regenerate); contact
profile AI summary/next action; Email Templates tab personalization box
(contact picker + template text); Shell AI button opens Copilot drawer chat
(proposed actions only); Settings AI section (configured boolean only,
enabled/auto-classify/suggested toggles, models, month usage vs budget cap,
recent usage table). Every AI surface shows clear not-configured state with
OPENROUTER_API_KEY .env instruction; never fake AI output or expose the key.

API & webhooks (Phase 12): Settings section components/ApiSettings.tsx for
the selected business (api_keys.manage; graceful permission state): usage
chips, API keys list (prefix/scopes/usage/last-used/IPs, active/revoked/
expired, rotate/revoke), create key form with scope pill toggles + IP
allowlist + rate limit, webhooks list (url/events/secret prefix/failures/
disabled reason, test ping, deliveries expandable log + retry, pause/
activate, rotate secret, delete), create webhook form with event pill
toggles, copy-once secret banner (copy/hide, never re-shown), curl examples
with placeholder key + sync/tombstone/signature verification notes, OpenAPI
/docs reference. Secrets from create/rotate responses live only in local
state until hidden; never persisted in frontend storage.

## Phase 13: PWA, search, calendar/booking, polish

- PWA: public/manifest.webmanifest (SellWithMI CRM, 192/512/maskable
  icons), hand-written public/sw.js — app shell cached, offline.html
  fallback, /api and /health network-only (private data never cached),
  push display + notification click deep link. lib/pwa.ts captures
  beforeinstallprompt + update-available; Shell shows install/update
  toast; register only in production builds.
- Cmd/Ctrl+K CommandPalette: debounced /api/v1/search, grouped results,
  arrow/enter/escape, recent items (localStorage titles/urls only), quick
  actions, business switch. Result click switches business then navigates;
  Pipeline ?deal_id= and Inbox ?conversation_id= deep links open the record.
- Calendar page month/list from /api/v1/calendar + booking page manager
  (create/copy public link/delete, recent bookings). Public /book/:slug
  and /book/manage/:token render without auth, SellWithMI styling, slots
  shown in the page timezone.
- Settings > Notifications & app: preference toggles, enable push on this
  device (Notification permission + PushManager subscribe with server
  VAPID public key), test push, install button, honest not-configured
  state. Bell: type label, mark all read, click marks read + deep-links.
- Fluent import: Contacts import preset toggle (Generic/FluentCRM) and
  Projects "Import FluentBoards CSV" with result/errors.
- Polish rules: routes lazy-loaded (keep new pages lazy), skeleton
  placeholders not spinners, dark mode via html.dark token overrides in
  index.css (persisted, respects prefers-color-scheme first visit),
  mobile bottom nav from visible nav items + More sheet, visible
  :focus-visible ring, aria-labels on icon-only buttons, error boundary +
  real 404 page, Hungarian accents (Ágnes, Béla, Pécs) must render — UTF-8
  everywhere, no mojibake.

## Finance ledger + dashboard graphs (2027-01-01)

- Finance default tab is the Excel-like Ledger (All Businesses + single
  business): inline add/edit/duplicate/delete, filters, signed amounts,
  totals grouped by currency (never summed across currencies), HUF shown
  as Ft. Automatic subscription/invoice payments are annotation-only in
  the ledger; manual income/expenses are fully editable.
- Ledger import modal supports CSV/XLSX preview, editable column mapping,
  duplicate skipping, and per-row errors before importing.
- Dashboard finance graphs use analytics `finance_series`,
  `finance_by_category`, `finance_by_business`, and `finance_by_account`;
  currency selector + 6/12/24-month timeline; no graphs when finance
  figures are redacted (no finance.view).

## Email settings UX (2027-01-01, redesign)

- Settings tabs: General / Email (`/settings?tab=email`) / Logs.
  The Email tab is organised by goal, never by the
  connection/identity/assignment model: overview first with three
  purpose cards (System email = password recovery/invites, Campaign
  senders per business, Personal inboxes per user+business) showing
  count, configured/missing status, business coverage, health
  warnings and an Add button, plus a setup checklist for whatever is
  missing (system, campaign sender per business, inbox, unfinished
  setups, warnings) with one-click actions into the wizard.
- One "Add email account" wizard (`components/EmailAccountWizard.tsx`,
  shared bits in `components/emailShared.tsx`) for add AND edit:
  1 What is it for? (system/campaigns+ business/inbox+ business, plus
  extra-role checkboxes incl. one-to-one; system+campaigns is blocked
  with a plain explanation) -> 2 Provider preset (Google Workspace/
  Gmail smtp.gmail.com:587 TLS + imap.gmail.com:993 SSL with app-
  password note, Microsoft 365 smtp.office365.com:587 +
  outlook.office365.com:993, Amazon SES SMTP, Amazon SES API keys,
  Custom; server fields auto-filled, Advanced collapsed; SES regions
  shown with friendly names, SMTP host auto-filled, SES SMTP
  credentials vs AWS access keys explained in one line each, sandbox/
  verified-domain reminder, SES-cannot-receive warning for inboxes)
  -> 3 Sender name/email/reply-to + credentials (write-only, show/hide,
  blank-on-edit keeps, validation; IMAP same-password default) ->
  4 Who can use it? (business multi-select chips, campaign everyone-
  eligible vs selected people, inbox business+person, default toggles;
  existing access the simple model cannot express is listed and kept
  verbatim unless unticked; legacy shared inbox becomes per-person)
  -> 5 Test & finish (saved summary, test connection, send test,
  SPF/DKIM/DMARC check with copyable found records + labelled
  suggested SPF/DMARC and provider DKIM guidance; DKIM keys are never
  invented). Save runs connection -> identity -> assignments on the
  existing APIs only; on failure it says what was/was not saved and
  retry reuses the created connection/identity (PATCH, no duplicates).
  Connections with no identity appear under "Needs finishing".
  Payload note: always send concrete host/port/imap_port (explicit
  nulls crash backend create; defaults apply only at insert).
- Existing accounts are grouped by purpose (an account appears under
  each job it does), searchable, with sender/provider/business+person
  chips/health/last-tested/warnings and Edit (same wizard prefilled),
  Test, Send test, Domain check, Disable/Enable, Delete (identity,
  plus its connection when it was the only identity). Technical
  details (hosts, ports, TLS, region, limits, secret saved/not-set)
  live only under a per-row Details disclosure. Empty state has one
  CTA with examples (sales@khutbif-ai.hu campaign sender vs personal
  inbox). Loading/error/success states throughout; secrets never
  displayed.
- Regular users keep the read-only view of senders/inboxes assigned
  to them (plain-language labels). Campaign/sequence sender pickers
  list campaign-assigned identities; inbox compose/reply pickers list
  inbox-assigned identities; Email/Inbox banners point to
  Settings -> Email.

## Contacts inline create (2027-01-01)

- New/Edit contact form: company, tags and lists are searchable comboboxes
  (`components/ContactPickers.tsx`), always shown even when empty. Typing
  filters existing records; Enter or clicking Create '<name>' creates the
  tag/list/company inline and selects it immediately (chips removable);
  an exact case-insensitive match reuses/selects the existing record
  instead of duplicating. Company quick-create takes name + optional
  website/domain in an in-flow panel (never modal-in-modal); panels render
  in-flow so modal scroll never clips them. Enter inside a picker never
  submits the contact form; arrow keys + Escape work; create errors show
  inline and preserve all form input; Save is disabled while an inline
  create is in flight; created records are upserted into the TanStack
  Query cache and the tags/lists/companies queries invalidated.

## Finance Sheet mode (2027-01-01)

- Ledger has Professional view | Sheet mode toggle. Sheet is an Excel
  grid (Tab/Enter/arrows/Esc, Ctrl+D fill down, Ctrl+Shift+D duplicate,
  TSV paste, controlled category/business/type/currency/status/recurring
  dropdowns, HU amount parsing, blank rows at bottom).
- No autosave: Save (Ctrl+S) persists all dirty/new/deleted rows in one
  atomic bulk call and stays in Sheet mode with cursor preserved;
  Save & Close (Ctrl+Shift+S) returns to Professional view. Dirty
  count + unsaved warnings; automatic rows greyed/locked except
  category/source annotation.

## Email templates, footer, recipient preview (2027-01-01)

- Templates per business: private (creator only) or shared, purpose
  reply/campaign/general, variable picker, create from Email Templates
  or Inbox draft; inserting in a reply renders variables for the actual
  conversation contact and preserves typed text.
- Business footer + my-signature per business (Email -> Footer &
  signature); reply/compose recipient preview (desktop/mobile, HTML/
  text) uses backend preview endpoint so preview matches sent mail;
  signature then footer appended exactly once, campaign unsubscribe
  automatic and never duplicated.

## Admin Logs UI (2027-01-01)

- Settings -> Logs tab, owner/admin in All Businesses only: counts,
  show-warnings + capture-warnings toggles, retention settings,
  search/filters, pagination 10/50/100, detail drawer with stack/
  context/copy, delete one/filtered/all with confirmation.

## Per-business dashboard funnel (2027-01-01)

- Specific-business dashboard: pipeline funnel is the hero directly under
  the header/period picker (`components/PipelineFunnel.tsx`, variant
  `hero`). Collected-revenue-by-business chart + revenue-share donut are
  All-Businesses-only; finance KPI cards and FinanceAnalytics cashflow
  graphs stay below the funnel. All Businesses keeps revenue hero + the
  standard funnel (with CSV export) lower down; no separate Reports page.
- True funnel: one continuous connected shape — centered SVG trapezoid
  segments with shared boundary widths (each segment's top width equals
  the previous segment's bottom width, white seams, no gaps or detached
  rectangles). Boundary widths blend count-proportional width
  (square-root scaled, readable minimum so zero/small stages stay
  visible but narrower) with an ideal taper profile, with the
  per-segment drop clamped so a cliff (10 -> 0) still tapers smoothly.
  Colours: vibrant position palette teal -> green -> lime -> amber ->
  orange -> violet (then blue/pink/cyan/indigo); a custom non-grey stage
  colour is respected (darkened when white text would be unreadable),
  seeded grey falls back to the palette, Won is Sellwithmi green, Lost
  muted rose with hatch + X (never color alone), won gets a check.
  Zero-count segments keep their colour desaturated at reduced opacity
  — never grey/dashed. Subtle vertical gradient, white bold stage name
  + big count inside the segment, hover lift + brightness, rich tooltip,
  visible focus glow. A conversion chip with a down arrow sits on the
  seam between segments; entered/current, conversion, lost, avg days,
  MRR and one-time value sit in an aligned right-hand metrics column on
  desktop and a compact list under the funnel on mobile. Full numbers
  are in the segment button's aria-label; clicking opens
  `/pipeline?pipeline_id=&stage_id=`.
- Pipeline selector: that business's pipelines, default/first preselected,
  last choice remembered per business in localStorage
  (`crm-funnel-pipeline:<business_id>`; a deleted pipeline falls back to
  default/first). All-Businesses funnel also has a business selector.
- Toggle Current snapshot (hero default) vs Entered in period (standard
  default); the dashboard period picker drives entered/conversion/lost
  in both modes. Empty states: no pipeline (create prompt), no stages,
  zero leads (desaturated coloured bands + Add leads), entered-zero hint to switch to
  snapshot, single-stage note. No chart library for the funnel (CSS/SVG).

## Inbox add-to-pipeline + deal description (2027-01-01)

- Shared DealForm (Pipeline, contact, Inbox) with description, auto-
  selected single/default pipeline/stage/product/company/owner, all
  editable. Inbox "Add to pipeline" prefilled from thread, duplicate
  warning with open-existing/create-anyway, success toast Open deal.
- AI thread summary in the form: full thread or selected messages,
  fills editable description; not-configured state inserts excerpt.
  Deal cards/drawer show/edit description.

## Navigation matrix + Dashboard Insights (2027-01-01)

- One pure metadata source, `lib/navigation.ts` (no React): each nav item
  has a group, a context (`all` = All Businesses only, `business` = one
  selected business only, `both`) and an optional permission (string, or
  any-of list). `ROLE_PERMISSIONS` mirrors `backend/app/permissions.py`
  exactly (owner `*`, admin, manager, sales, team, finance, viewer);
  membership roles already arrive on `/auth/me`, so no backend change.
  Sidebar, mobile bottom nav, More sheet, Cmd+K actions/pages/recents
  and the direct-URL guard (`components/NavGuard.tsx`) all filter
  through it. UI filtering is UX only; backend checks are unchanged.
  Matrix tests: `npm run test:nav` (Node built-in runner, no new deps).

  | Group | Item | Context | Permission |
  |---|---|---|---|
  | Overview | Dashboard | both | always (backend-scoped/redacted) |
  | Overview | Calendar | both | any of projects/deals/finance/email `.view` |
  | Sales | Contacts | both (aggregate in All) | contacts.view |
  | Sales | Pipeline | business | deals.view |
  | Sales | Inbox | both (aggregate in All) | inbox.view |
  | Sales | Products | business | products.view |
  | Marketing | Email | business | email.view |
  | Marketing | Automations | business | automations.view |
  | Operations | Projects | both (aggregate in All) | projects.view |
  | Money | Finance | both (aggregate in All) | finance.view |
  | System | Settings | both | always (personal sections) |

  In All Businesses a `both` item shows when ANY membership grants the
  permission (aggregate APIs scope rows to those businesses); in a
  specific business only that membership's role counts. Pipeline, Email,
  Automations and Products are per-business pages (verified: no true
  aggregate view), so they are hidden in All Businesses. Group labels
  are subtle uppercase on the charcoal sidebar / More sheet. Mobile
  bottom nav takes Dashboard/Inbox/Pipeline/Projects first and fills
  gaps from the remaining visible items; More shows all visible items
  grouped. Header primary action follows visibility (New Deal, else
  New Contact); the AI copilot button needs ai.use in context.
- Switching context while on a page hidden in the new context redirects
  to the Dashboard with a small dismissible notice. A direct URL to a
  hidden page shows a friendly state instead: select-a-business buttons
  (only businesses where the item would be visible) for context, or a
  no-permission explanation for role. A remembered business that is no
  longer accessible falls back to All Businesses with a notice.
- Settings submenus: General always (profile, 2FA/sessions,
  notifications, businesses list in every context); Email and Logs tabs
  only for Owner/Admin in All Businesses (`?tab=email|logs` elsewhere
  gets the friendly hidden state; Email/Inbox banners switch context
  first and hide their button for non-admins). Per-business General
  sections (team, AI, API & webhooks, audit log) render only in a
  specific-business context, filtered by users.manage (invite/role/
  remove controls; list is read-only otherwise), ai.view,
  api_keys.manage and audit.view respectively. All Businesses General
  offers business buttons into those sections instead of silently using
  the first business.
- Reports is removed entirely (no sidebar/mobile/Cmd+K entry; Cmd+K
  recents to /reports are dropped). `/reports` redirects to
  `/#insights` with a "Reports now lives in Dashboard Insights" notice.
  Dashboard is the single analytics home: its Insights section (own
  period selector, default 90d) holds revenue by business (All
  Businesses only), by salesperson and by product (all time) — hidden
  behind a finance.view note when finance figures are redacted — plus
  the full lost-reason breakdown (CSV export, all exit notes; needs
  deals.view) and the AI rejection summary for the Insights period.
  The All-Businesses funnel is non-compact again so its CSV export
  survives; forecast stays on the dashboard. No duplicate compact
  lost/AI cards elsewhere on the dashboard.
