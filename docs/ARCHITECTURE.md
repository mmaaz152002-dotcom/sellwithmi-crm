# Architecture (Phase 0–2)

Monorepo: `backend/` FastAPI + SQLAlchemy + Alembic + Pydantic;
`frontend/` React TS + Vite + Tailwind + TanStack Query + React Router.
PostgreSQL in Docker/production; SQLite fallback locally via `DATABASE_URL`.
Redis/MinIO/Mailpit in Compose; worker is a placeholder until Phase 7+.

Entities now: User, Business, Membership(role), RefreshToken, ActionToken
(password reset/invite), AuditLog. Later phases add Contact/Company, Pipeline/
Stage/Deal/LineItem/StageHistory, Product/Plan, Subscription/Invoice/Payment,
Email*, Automation*, Project/Task, ApiKey/Webhook — all business-scoped.

Auth: Argon2id passwords; JWT access (30m) + rotating opaque refresh (7d,
hashed at rest), both httpOnly SameSite=Lax cookies; CSRF guard header on
cookie mutations. 2FA can be added without rework (user-level flag + login step).
