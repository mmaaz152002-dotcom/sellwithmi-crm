ROLES = ["owner", "admin", "manager", "sales", "team", "finance", "viewer"]
PERMISSIONS = {
    "owner": {"*"},
    "admin": {"business.view","settings.edit","users.manage","contacts.view","contacts.edit","contacts.delete","deals.view","deals.edit","deals.delete","products.view","products.manage","pipelines.manage","email.view","email.edit","email.send","email.accounts.manage","inbox.view","inbox.edit","inbox.send","automations.view","automations.edit","projects.view","projects.edit","finance.view","finance.edit","api_keys.manage","booking.manage","ai.view","ai.use","ai.manage","audit.view"},
    "manager": {"business.view","users.view","contacts.view","contacts.edit","deals.view","deals.edit","deals.delete","products.view","products.manage","pipelines.manage","email.view","email.edit","email.send","email.accounts.manage","inbox.view","inbox.edit","inbox.send","automations.view","automations.edit","projects.view","projects.edit","finance.view","booking.manage","ai.view","ai.use"},
    "sales": {"business.view","contacts.view","contacts.edit","deals.view","deals.edit","products.view","email.view","email.edit","email.send","inbox.view","inbox.edit","inbox.send","automations.view","projects.view","booking.manage","ai.view","ai.use"},
    "team": {"business.view","contacts.view","projects.view","projects.edit"},
    "finance": {"business.view","contacts.view","deals.view","products.view","finance.view","finance.edit","projects.view"},
    "viewer": {"business.view","contacts.view","deals.view","products.view","projects.view"},
}
def has_permission(role: str, permission: str) -> bool:
    perms = PERMISSIONS.get(role, set())
    return "*" in perms or permission in perms
