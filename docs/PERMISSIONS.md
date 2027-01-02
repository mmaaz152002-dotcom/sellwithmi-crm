# Permission matrix (backend-enforced)

Roles are DB-configurable in All Businesses -> Settings -> User Roles
(migration 0027): owner/admin (all), manager (all except core settings),
cfo (manager minus marketing create/send), sales, team, finance, viewer,
plus custom roles. One global role per user; business access per user.
Source of truth: `user_roles` table seeded from `backend/app/permissions.py`;
also `GET /api/v1/admin/roles`. Table below is the legacy default snapshot.

| Permission | owner | admin | manager | sales | team | finance | viewer |
|---|---|---|---|---|---|---|---|
| business.view | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| settings.edit | ✓ | ✓ | | | | | |
| users.manage | ✓ | ✓ | | | | | |
| contacts.view | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| contacts.edit | ✓ | ✓ | ✓ | ✓ | | | |
| contacts.delete | ✓ | ✓ | | | | | |
| deals.view/edit | ✓ | ✓ | ✓ | ✓ | | view | view |
| deals.delete | ✓ | ✓ | ✓ | | | | |
| products.view | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| products.manage / pipelines.manage | ✓ | ✓ | ✓ | | | | |
| email.view | ✓ | ✓ | ✓ | ✓ | | | |
| email.edit | ✓ | ✓ | ✓ | ✓ | | | |
| email.send | ✓ | ✓ | ✓ | ✓ | | | |
| email.accounts.manage | ✓ | ✓ | ✓ | | | | |
| inbox.view/edit/send | ✓ | ✓ | ✓ | ✓ | | | |
| automations.edit | ✓ | ✓ | ✓ | | | | |
| projects.view/edit | ✓ | ✓ | ✓ | view | ✓ | view | view |
| finance.view | ✓ | ✓ | ✓ | | | ✓ | |
| finance.edit | ✓ | ✓ | | | | ✓ | |
| api_keys.manage | ✓ | ✓ | | | | | |
| booking.manage | ✓ | ✓ | ✓ | ✓ | | | |
| ai.view/use | ✓ | ✓ | ✓ | ✓ | | | |
| ai.manage | ✓ | ✓ | | | | | |
| audit.view | ✓ | ✓ | | | | | |

Analytics (Phase 6): dashboard requires business.view; finance figures inside
it require finance.view (otherwise redacted to zero with finance_access=false);
funnel/lost-reasons/forecast require deals.view. All-businesses analytics only
aggregate businesses where the user holds the relevant permission.

Inbox (Phase 8): conversations/mailboxes require inbox.view; triage/actions
inbox.edit; reply/compose inbox.send; mailbox connect/delete reuses
email.accounts.manage. One-click actions additionally recheck the underlying
permission (deals.edit, contacts.edit, email.edit). All-businesses inbox only
aggregates businesses where the user holds inbox.view. Finance mini-panel in
a thread requires finance.view.

Automations (Phase 9): list/runs/templates require automations.view
(owner/admin/manager/sales); create/edit/delete/clone/enroll/test-run/
process-due/run-scans/webhook-secret require automations.edit
(owner/admin/manager). Viewer/team/finance have no automation access.
Webhook trigger is public but requires the per-automation secret header.

AI (Phase 11): ai.view reads settings/usage/cached summaries; ai.use runs
classify/suggested-reply/personalize/summaries/briefing/copilot; ai.manage
edits per-business AI settings/budget/models. Copilot finance data only with
finance.view; rejection summary also requires deals.view. All AI records are
business-scoped; the OpenRouter key is backend-env only and never returned.
