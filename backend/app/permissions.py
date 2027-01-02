"""Role/permission catalog + resolution.

Roles are DB-configurable (user_roles table, Settings -> User Roles);
the dicts below are the seeded defaults and the fallback when no DB row
exists (fresh installs before migration seed, unit tests). Membership.role
is kept synced to the user's single global role, so every existing
has_permission(m.role, ...) call site — REST and MCP alike — resolves the
configured permissions. DB lookups are cached briefly; role edits
invalidate the cache in-process.
"""
import json
import time

PERMISSION_GROUPS = [
    ("Dashboard", [("dashboard.view", "Dashboard", "view")]),
    ("Contacts", [("contacts.view", "Contacts", "view"),
                  ("contacts.edit", "Contacts", "edit"),
                  ("contacts.delete", "Contacts", "delete")]),
    ("Pipeline & deals", [("deals.view", "Deals", "view"),
                          ("deals.edit", "Deals", "edit"),
                          ("deals.delete", "Deals", "delete"),
                          ("products.view", "Products", "view"),
                          ("products.manage", "Products", "configure"),
                          ("pipelines.manage", "Pipelines", "configure")]),
    ("Inbox", [("inbox.view", "Inbox", "view"),
               ("inbox.edit", "Inbox", "edit"),
               ("inbox.send", "Inbox send", "edit")]),
    ("Marketing (email)", [("email.view", "Campaigns/sequences/smart links", "view"),
                           ("email.edit", "Campaigns/sequences/smart links", "edit"),
                           ("email.send", "Campaign send", "edit"),
                           ("email.brand.manage", "Footer/brand/shared templates", "configure")]),
    ("Automations", [("automations.view", "Automations", "view"),
                     ("automations.edit", "Automations", "edit")]),
    ("Projects", [("projects.view", "Projects & tasks", "view"),
                  ("projects.edit", "Projects & tasks", "edit")]),
    ("Finance", [("finance.view", "Finance", "view"),
                 ("finance.edit", "Finance", "edit")]),
    ("Assistant (AI)", [("ai.view", "AI features", "view"),
                        ("ai.use", "Chatbot/copilot", "edit"),
                        ("ai.manage", "LLM settings", "configure")]),
    ("Core settings", [("business.view", "Businesses", "view"),
                       ("business.manage", "Business create/delete", "configure"),
                       ("settings.edit", "Business settings", "configure"),
                       ("email.accounts.manage", "Email SMTP/SES", "configure"),
                       ("logs.view", "Logs", "view"),
                       ("logs.manage", "Logs delete/settings", "configure"),
                       ("mcp.manage", "MCP settings", "configure"),
                       ("api_keys.manage", "API keys & webhooks", "configure"),
                       ("users.view", "Users", "view"),
                       ("users.manage", "Users", "configure"),
                       ("roles.manage", "User roles", "configure"),
                       ("audit.view", "Audit log", "view"),
                       ("booking.manage", "Booking", "configure")]),
]
ALL_PERMISSIONS = [k for _, items in PERMISSION_GROUPS for k, _, _ in items]
CORE_PERMISSIONS = {"ai.manage", "email.accounts.manage", "logs.view",
                    "logs.manage", "mcp.manage", "api_keys.manage",
                    "users.manage", "roles.manage", "business.manage",
                    "settings.edit"}
CRITICAL_ADMIN_PERMISSIONS = {"users.manage", "roles.manage"}

_MANAGER = [p for p in ALL_PERMISSIONS if p not in CORE_PERMISSIONS]
_CFO = [p for p in _MANAGER if p not in
        {"email.edit", "email.send", "automations.edit", "email.brand.manage"}]

ROLE_META = {
    "owner": ("Owner", "Legacy full access (all permissions).", 0),
    "admin": ("Admin", "All access, including core settings.", 1),
    "manager": ("Manager", "All access except core settings (LLM, Email SMTP, Logs, MCP, Users, API keys, businesses).", 2),
    "cfo": ("CFO", "Manager access except marketing create/send (view-only campaigns); inbox and finance full.", 3),
    "sales": ("Sales", "Contacts, deals, inbox, email.", 4),
    "team": ("Team", "Projects and contacts view.", 5),
    "finance": ("Finance", "Finance and read-only sales data.", 6),
    "viewer": ("Viewer", "Read-only.", 7),
}
ROLES = list(ROLE_META)
ROLE_RANK = {k: len(ROLES) - i for i, k in enumerate(ROLES)}

PERMISSIONS = {
    "owner": {"*"},
    "admin": set(ALL_PERMISSIONS),
    "manager": set(_MANAGER),
    "cfo": set(_CFO),
    "sales": {"business.view", "dashboard.view", "contacts.view", "contacts.edit",
              "deals.view", "deals.edit", "products.view", "email.view",
              "email.edit", "email.send", "inbox.view", "inbox.edit",
              "inbox.send", "automations.view", "projects.view",
              "booking.manage", "ai.view", "ai.use"},
    "team": {"business.view", "dashboard.view", "contacts.view",
             "projects.view", "projects.edit"},
    "finance": {"business.view", "dashboard.view", "contacts.view",
                "deals.view", "products.view", "finance.view",
                "finance.edit", "projects.view"},
    "viewer": {"business.view", "dashboard.view", "contacts.view",
               "deals.view", "products.view", "projects.view"},
}

_cache: dict[str, tuple[float, set]] = {}
_CACHE_TTL = 5.0


def invalidate_role_cache():
    _cache.clear()


def role_permissions(role: str) -> set:
    now = time.monotonic()
    hit = _cache.get(role)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    perms = None
    try:
        from .db import SessionLocal
        from .models import UserRole
        db = SessionLocal()
        try:
            row = db.query(UserRole).filter_by(key=role).first()
            if row is not None:
                perms = set(json.loads(row.permissions or "[]"))
        finally:
            db.close()
    except Exception:
        perms = None
    if perms is None:
        perms = set(PERMISSIONS.get(role, set()))
    _cache[role] = (now, perms)
    return perms


def has_permission(role: str, permission: str) -> bool:
    perms = role_permissions(role)
    return "*" in perms or permission in perms


def expand(perms) -> list:
    return sorted(ALL_PERMISSIONS if "*" in perms else perms)
