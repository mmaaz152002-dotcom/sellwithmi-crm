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
  Needs Attention, AI Briefing. **Funnel chart is required on the
  specific-business dashboard only** (never All Businesses, which also
  has no lost counter and fetches no funnel analytics): per pipeline,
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
- Navigation never flashes white (2027-01-02): the Shell (sidebar/
  header) stays mounted across routes — lazy-route Suspense boundaries
  live inside the content area (public routes have their own), never
  around the Shell. Content shows a layout-shaped `PageSkeleton`
  (components/PageLoading.tsx, variant per route from
  lib/pageSkeleton.ts) while a chunk/first data load is pending;
  page-level "Loading…" text/spinner-only states are not allowed.
  Nav hover/focus/touch prefetches the route chunk; a thin green top
  progress bar appears only if loading exceeds ~120ms; page enter is
  180ms fade + 6px rise keyed by pathname (query/filter changes do
  not re-animate). QueryClient staleTime 30s: revisits render cached
  content instantly, background refetches keep previous content
  (skeletons key on isLoading, false once data exists).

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

Automations (Phase 9 + visual builder Phase A+B): /automations is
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
trigger node (any-of multi-trigger summary), entry-condition gate,
color-coded step cards (icon/title/summary), branch Yes-green/No-red and
wait-for-event Event-green/Timeout-red columns merging back, "+" grouped
insert palette on every connector (Email template/custom/enroll-stop
sequence, Contact tag/list/lifecycle/score/owner/custom, Deal
create/move/won/lost/next action, Task create/notify, Flow
wait/condition/goal-exit/end, Integrations webhook/AI; ACTION_GROUPS in
lib/automationGraph.ts). Click a node for the config drawer with real form
fields per type (tag/list picker with inline create, shared-template picker
+ preview, custom email subject/body, pipeline/stage, exit-reason picker
for mark-lost, sequence, owner/assignee, custom field, wait fixed/until
datetime/wait-for-event reply-open-click-tag with timeout, condition
builder AND/OR rows + nested groups with value pickers for
tag/list/lifecycle/deal stage/product owned/classification/subscription
status/email activity, goal conditions, webhook, AI) — no raw JSON
anywhere; trigger drawer holds the any-of trigger list (add/remove, each
with tag/form/pipeline-stage/classification/list/lifecycle config
pickers), entry conditions, re-entry/cooldown, webhook secret (shown
once/regenerate). List cards show multi-triggers and goal-met counts.
Drag reorders within a column (move up/down buttons too), duplicate/delete,
undo/redo (Ctrl+Z/Y), debounced autosave draft with status indicator
(autosave never changes publish status; pause always allowed first),
Publish runs server validation and pins errors to nodes. Old form builder
removed. Test/enroll panel: contact picker, dry-run (would-do steps, no
side effects) vs real enroll, inline step results. Process-due / run-scans
buttons show human results (see Automation buttons below). Contact profile overview has enroll/dry-run card.
AI step classify/summarize/draft (Phase 11).
Node-config panel (2027-01-02 deep review): drag-resizable from its left
edge (grip handle, 320-1180px capped at 92% viewport, arrow keys resize,
Home/double-click resets), two widths remembered per user in
localStorage (`crm-automation-panel:<user_id>`, pure
`lib/automationPanel.ts` + `npm run test:panel`): normal steps 400px
default, email-editor steps (send_custom_email, send_email in custom
mode) 860px default with a full-screen expand toggle (Esc exits; editor
state survives). Under `sm` the panel is a bottom sheet (82dvh), no drag
handle. The shared EmailBlockEditor is container-aware (`@container`):
canvas + 300px settings side-by-side only when the editor itself is
>=760px wide, otherwise settings stack below — never keyed to viewport
breakpoints, so narrow panels/modals stay usable. Send-email step has
explicit Template | Custom mode, sender picker (campaign identities,
business-default fallback, empty state points to Settings -> Email),
template preview iframe + optional subject override; custom email shows
the same block editor with preview desktop/mobile/dark + send-test.
Insert palette is searchable with per-action descriptions. Condition
builder covers every backend field grouped Contact/Deal/Email &
subscription with name pickers (owner/company/pipeline stored as ids),
chip multi-select for "is one of", and empty-value warnings. Wait
durations are days/hours/minutes; wait-until converts UTC<->local
correctly. Move/won stage pickers store the stage name (matched in the
deal's own pipeline at runtime; lost stages hidden for move).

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

## Email editor workspace (2027-01-02, UI/UX overhaul)

- Template edit, campaign wizard and cold-sequence edit are full-screen
  portaled workspaces (portal to body: the Shell page-enter transform
  otherwise shrinks `fixed inset-0` to the content area). Sticky header:
  back, name, visibility/status, autosave state, Send test, Save /
  Save & close (campaigns: step pills, compact "2/4 Content" on phones,
  Save draft + Continue/Launch). No cramped stacked modals for editing.
- `EmailBlockEditor` layout props (API backward compatible, automation
  panel embed unchanged): `layout="fill"` fills the workspace,
  `header` renders the sticky workspace header, `inspectorExtra` adds a
  context tab (Template/Campaign/Step) to the right inspector,
  `previewExtra` shows the recipient preview inside Preview view.
  Body is container-query based: left block palette >=1100px container,
  canvas + 320px inspector (Block / Email settings / context tabs)
  >=760px, stacked with an Add-block menu below that. Slim toolbar:
  Edit|Preview toggle, Checks (badge + right drawer), undo/redo, and a
  More overflow menu (Raw HTML, Starters, Brand kit, Saved blocks,
  Import, Media, Version history). Lite mode (footer/signature) has no
  Email-settings tab.
- Canvas text/HTML blocks render through `sanitizeCanvasHtml`
  (lib/emailDesign.ts allowlist mirroring the backend sanitizer) —
  design JSON from another user must never execute in the editor.
  Compiled previews stay in sandboxed iframes.
- Campaign saves are single-flight through one queue (Save/Continue/
  autosave/test/launch never race; a new campaign is created exactly
  once) and header/list actions disable while pending. Review-step
  load failure shows error + Retry checks, never an endless skeleton.
  Pace numeric fields are strings while editing so they can be cleared;
  preheader can be cleared (empty sends null, never the old value).
  `scheduled_at` converts ISO<->datetime-local in the viewer's timezone
  (lib/campaignPace.ts; naive API timestamps are UTC, backend
  routers/email.py `iso()` now emits the +00:00 offset).

## Email block editor (2027-01-01)

- Shared `components/EmailBlockEditor.tsx` (+ pure `lib/emailDesign.ts`,
  node tests `npm run test:email-design`): used by campaign form,
  sequence steps, template form, automation send-email/custom-email
  drawer (full mode) and business footer + my signature (lite mode:
  no footer/preheader/starters). Inbox reply/compose stays plain text;
  templates inserted there render from the same compiled bodies.
- Canvas: palette (section 1/2/3 col, heading, text, image, button,
  divider, spacer, social, product/deal card with product picker, HTML
  block), drag reorder + up/down, duplicate/delete (footer locked),
  save-as-saved-block, per-block/section settings (background/border/
  radius/padding/alignment/width), conditional show-if (tag/lifecycle,
  invert), image upload/media library (alt required) or URL + link
  wrap, UTM builder on links.
- Rich text: contentEditable + toolbar (email-safe fonts, size, H1-H3/
  paragraph/quote, bold/italic/underline/strike, color/highlight,
  lists, alignment, line height, link+UTM, clear formatting,
  undo/redo; paste as plain text). No new dependency; server sanitizes.
- Subject helper (length/spam/caps warnings), variable picker with
  fallback, preheader + email settings, brand kit apply/edit + logo
  insert, saved blocks insert/delete, starter templates, raw-HTML mode
  toggle + HTML import as block, preview desktop/mobile/dark (dark
  forces the compiled media query) + plain text + send test, checks
  tab (warnings, link checker, HTML size).
- Layout is container-query based (see Automations panel note): the
  settings column appears only at >=760px editor width.
- Design compiles server-side (debounced) — preview/checks match sent
  mail; parent forms persist design_json + compiled html/text.
  Undo/redo history, autosave draft for existing template/campaign
  (PATCH, status untouched), localStorage draft for new template/
  campaign, version history restore when entity id is known.

## Professional campaigns + paced sending (2027-01-01)

- `components/Campaigns.tsx` (Email -> Campaigns): list with search,
  status filter chips, archived toggle, status chips, audience +
  sent/open/click/bounce/unsubscribe counts+rates, progress bar
  (sent/remaining/next batch/ETA), Report/Edit/Pause/Resume/Edit pace/
  Cancel remaining/Duplicate/Archive actions.
- Wizard Audience -> Content -> Schedule -> Review: name + sender
  identity; audience builder (all subscribed, list/tag/segment chips,
  lifecycle, custom-filter rows incl. custom fields, exclusions
  tags/lists/lifecycle/already-sent campaigns, always-on suppression
  note) with live count + breakdown panel and snapshot/dynamic choice;
  content step is the shared block editor + recipient preview + A/B
  subject; schedule Immediate/Scheduled/Paced daily (per-day, start
  date/time, timezone default Europe/Budapest/business, weekdays-only,
  burst vs spread hours, ramp +N/+% + cap) with live finish estimate
  (lib/campaignPace.ts mirrors server rules, node tests
  `npm run test:campaign-pace`; pace-preview API confirms account-cap
  lower-wins); review checklist (identity/audience/pace/subject+
  preheader/spam/links/images/test email/DNS) with test-send, then an
  exact launch confirmation modal (recipients, removals, sender,
  subject, pace, finish date). Draft save at any step; editor autosave
  for existing drafts.
- Detail/report: KPI cards, progress + caps today, funnel bars,
  per-day sent/opened/clicked chart, top links, device/client (empty
  state until events exist), recent failures (full detail in Logs),
  paginated recipient activity with status/search. Edit-pace modal for
  launched/paused campaigns reuses the schedule fields with remaining
  count. Report/list poll while sending (15-20s).

## Admin Logs UI (2027-01-01)

- Settings -> Logs tab, owner/admin in All Businesses only: counts,
  show-warnings + capture-warnings toggles, retention settings,
  search/filters, pagination 10/50/100, detail drawer with stack/
  context/copy, delete one/filtered/all with confirmation.

## Per-business dashboard funnel (2027-01-01)

- Specific-business dashboard: pipeline funnel is the hero directly under
  the header/period picker (`components/PipelineFunnel.tsx`).
  Collected-revenue-by-business chart + revenue-share donut are
  All-Businesses-only; finance KPI cards and FinanceAnalytics cashflow
  graphs stay below the funnel. **All Businesses has no pipeline funnel
  and no lost counter** (2027-01-02): it is revenue/KPIs, collected-by-
  business + share, FinanceAnalytics cashflow, forecast, top customers/
  upcoming/activity/tasks/AI briefing and Insights only, and must not
  fetch funnel analytics (`FunnelSection` also renders/fetches nothing
  in All context if ever mounted there). No separate Reports page.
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
  seeded grey falls back to the palette, Won is Sellwithmi green with a
  check and is always the final segment — lost stages are never funnel
  segments (funnel truncates at first Won). Lost gets a separate counter
  card below the funnel (muted rose, X icon, never color alone): current
  lost, lost in period, closed-outcome lost rate, lost MRR/one-time
  value, top exit reasons; clicking opens the board filtered to Lost.
  Per-stage exited_lost stays in segment metrics.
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
  default/first). No business selector: the funnel only exists inside a
  specific business. CSV export stays on the specific-business funnel.
- Toggle Current snapshot (default) vs Entered in period; the dashboard
  period picker drives entered/conversion/lost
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
  Forecast stays on the dashboard; the pipeline funnel + lost counter
  are specific-business only (see funnel section), while the Insights
  lost-reason breakdown above stays in both contexts. No duplicate
  compact lost/AI cards elsewhere on the dashboard.

## Scalability hardening (2027-01-01)

- Shared `components/Pagination.tsx` (Logs pattern: showing range,
  25/50/100 per-page select, Previous/Next, page x of y) +
  `Paginated<T>` in `lib/api.ts`. Contacts (business + all),
  companies, inbox thread list use server pagination; page resets on
  business/filter/search change.
- Contacts selection: header checkbox selects the page; when the page
  is fully selected and total is larger, "Select all N matching"
  switches to `selectAllMatching` with the captured filter payload
  `{search,lifecycle,tag_id,list_id,segment_id}` sent to bulk/export
  endpoints. Selection clears on filter/business change, survives
  page changes.
- Pipeline board loads page 1 per stage; each column has
  "Load more (x of total)" fetching that stage's next page and
  appending de-duplicated cards. List view shows loaded board cards.
- CSV import modal: reads only the first 64 KB to guess headers,
  uploads, then polls the import job every 1s showing
  processed/total + created/updated/skipped/error counts, first
  errors, and an error-report CSV download. No row limit copy.
- Known limitation: contact/company pickers (deal form, finance,
  automations, projects, email, inbox compose, templates, AI) fetch
  the first 100 (`page_size=100`); searchable server pickers are a
  follow-up if a business outgrows that.

## Contacts bulk operations (2027-01-01)

- Selection works in a single business and in All Businesses: header
  checkbox selects the page (indeterminate state, keeps other pages'
  selections), row click toggles, shift-click applies the toggle to the
  range from the last clicked row, "Select all N matching" switches to
  the captured filter, Clear resets. Selection survives page changes,
  clears on filter/business change; in select-all-matching mode clicking
  a row materializes the visible page as an explicit selection.
- Sticky bulk bar (`components/ContactBulkBar.tsx`) with count (plus
  per-business breakdown in All) and grouped menus Organize / Engage /
  Danger. Organize: add/remove tags + lists (searchable picker, inline
  create on add; by name so All mode creates per business), lifecycle,
  owner, export selected/filtered CSV. Engage: add to pipeline
  (pipeline + open stage, skip-existing-open checkbox, optional title),
  enroll automation, enroll/stop sequence, email status, consent
  (source required when granting). Danger: soft delete with count;
  type-the-count confirmation when select-all-matching or >50.
- Owner/pipeline/automation/sequence targets are business-specific: in
  All mode those menu items enable only when the explicit selection is
  from one business (explained in the menu otherwise); universal
  actions run grouped per business server-side.
- Progress spinner while the bulk call runs; result toast shows
  succeeded/skipped/failed with humanized reasons and per-business
  breakdown (auto-dismisses only on clean success). Selection is
  preserved after actions so they can be chained; after delete, deleted
  contacts drop out (select-all-matching clears when fully deleted).


## Assistant / Copilot chat UI (2027-01-02)

- Assistant page and AI Copilot drawer render as real chats: user
  bubbles right (green), assistant left with Bot avatar, timestamps,
  safe markdown (bold/lists/tables/code/links, no raw HTML), suggestion
  chips, sticky composer (Enter send, Shift+Enter newline), auto-scroll.
- Live activity while working: animated status line driven by chat SSE
  events (Thinking -> Selecting/Running tool -> Waiting for approval ->
  Writing answer) with completed tool steps; tool cards are collapsible
  with friendly name, status, duration and formatted-money summary.
  Never render raw `*_minor` numbers, `Numbers:` debug lines or
  `Proposed:` plain lines; money shown is the `*_formatted` value.

## Auth refresh (2027-01-02)

- One typed API client rule, now with transparent refresh: any request
  failing 401 "Not authenticated" (expired 30-min access token)
  refreshes the session single-flight (`refreshSession()` in
  lib/api.ts — parallel requests share one in-flight refresh, a
  request sent before it finished retries without rotating again)
  and retries the original request once. Credential 401s (login,
  register, 2FA verify, password reset, invite accept, refresh
  itself) are real failures and never refresh/retry. Only a rejected
  refresh token ends the session (`setAuthFailureHandler` clears
  `me`, router redirects to /login); transient refresh failures
  (network/5xx) surface the original 401 and keep the user signed
  in. Uploads/downloads go through the same path. Raw fetches that
  bypass the client must do the same: Chatbot SSE
  (components/Chatbot.tsx) refreshes once on 401 and retries the
  stream POST once; a chat turn is never replayed via the plain
  endpoint after any SSE event/tool activity arrived (duplicate
  tools/approvals), and in-flight send/confirm are tagged with
  businessId — responses landing after a business switch are
  dropped. Tests: scripts/auth-refresh.test.mjs (`npm run test:auth`,
  in `npm test`).

## Projects bugfix (2027-01-02)

- Project/task forms validate before submit via pure
  lib/projectForms.ts (scripts/projects.test.mjs, `npm run
  test:projects`, in `npm test`): non-blank name/title, money
  non-negative/numeric/not overflowing (HU decimal comma accepted,
  converted to minor units), hours -> minutes, start <= due,
  estimate/manual minutes whole and bounded. Invalid input shows
  inline field errors and never reaches the API as silent failures
  (negative/NaN/Infinity money previously failed unmapped).
  Backend contract fixes behind it (delete cascades, stage/status
  sync, timer safety, template due_at) are in AGENTS.md Current
  status; UI must surface API 422s, not swallow them.

## Automation buttons (2027-01-02)

- Automations header buttons are plain-language actions, never raw
  JSON: "Process due waits" (title explains the worker also does
  this) and "Run scheduled scans" (title lists trial-ending/
  renewal/overdue-invoice/no-reply triggers), disabled while
  pending, result as a human status line ("Resumed N waiting
  enrollments" / "No waits were due" / "Scans started N runs" /
  "Scans ran — nothing matched", errors shown as-is). List cards:
  Activate (primary) / Pause, Open builder, Test / enroll, Clone,
  icon delete with aria-label + confirm; publish/clone/delete
  failures surface inline above the list (activate failure says to
  open the builder to fix validation).

## Won-deal Paid (2027-01-02)

- Pipeline won deals carry payment status Unpaid / Partially paid /
  Paid. Dragging (or moving) a deal into a Won stage opens "Mark
  won: <deal>" first — payment status radio cards with hints,
  amount received (Paid defaults to full amount due = one-time +
  setup + first recurring period; Partial must be entered
  explicitly and be < due, with inline validation), paid date
  (today default), method bank/cash/card/other; Cancel sends no
  move request. Recording a payment adds collected revenue in
  Finance (copy says so; changeable later in the deal drawer,
  same fields).
- Cards show a payment badge on won deals only: Paid (green, check,
  tooltip date + method), Partially paid · paid / due (amber),
  Unpaid · outstanding (amber outline) — never color alone.
  Board filter for won-unpaid/outstanding deals
  (`payment_status=outstanding`); selecting won deals shows a bulk
  bar (count, method, paid date, Mark paid, Clear) over
  bulk-payment-status. After any payment change, invalidate deal/
  board/deals/finance/ledger/analytics queries so collected,
  outstanding and MRR move everywhere at once.

## Smart Links (2027-01-02)

- Email page tab "Smart Links" (`components/SmartLinks.tsx`,
  helpers `lib/smartLinks.ts`), single-business only — hidden in
  All Businesses like Campaigns/Cold sequences (only Templates/
  Footer show there). List cards: name, Active/Paused badge,
  /s/<slug>, destination, action summary, placeholder + copy
  placeholder/public URL, clicks/human/unique/last-clicked,
  Stats/Edit/Pause-Activate/Delete (inline confirm, warns sent
  emails break). Search debounced 300ms; loading skeleton,
  error+retry, empty vs no-results states; shared btn-primary/
  btn-ghost + Sellwithmi colors; cards wrap on mobile.
- Create/edit modal: name, slug auto-derived from name until
  manually edited (backend still validates 3-80/reserved/unique),
  destination URL, active toggle, actions builder (add/remove
  rows, type select, per-type config with real pickers — tags/
  lists incl. new-name-on-first-click for add_*, automations,
  sequences, pipeline+stage with Lost stages hidden, custom
  fields with option values, lifecycle, members for owner/
  assignee/notify, task/webhook fields). Webhook secret is
  write-only: saved secret shows as blank "leave blank to keep"
  (sends "***"), explicit remove checkbox; never displayed.
- Stats modal: total/human/bot/unique/invalid-token KPIs, by
  source, by device (human), recent-clicks table (who/when/
  source/device/Human-Bot-Ununsigned + deduped/actions executed;
  action detail is an object — render stringified, never raw).
- Block editor: `SmartLinkPicker` (exported from SmartLinks.tsx)
  in button/image/product link fields and the rich-text link
  panel (selection saved/restored around the panel). Choosing a
  link sets href to `{{smart_link:<slug>}}` — NOT `smartlink:`,
  which the design compiler `_url` rejects and the canvas
  sanitizer strips; the placeholder survives compile/sanitize and
  is substituted per recipient at send time. Only active links
  are listed; a current placeholder for a paused/deleted link
  stays as its own option. Editor props/API unchanged, so
  campaign/sequence/template/automation embeds all get it.
