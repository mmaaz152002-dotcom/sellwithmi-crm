"""Single tool registry powering BOTH external MCP and the in-CRM chatbot.

Every tool registers metadata once here (name/group/read-write/scope/
approval tier + floor/default-enabled/description/input JSON schema/
handler). MCP tools/list, chatbot tool definitions, admin toggles/tiers
and usage aggregation all read this registry - there is no second
hand-maintained list (docs/MCP.md section 7.7).

Handler contract: handler(ctx, args) -> JSON-serializable dict.
ctx is a ToolContext with the already-authenticated caller and the
business ids the tool was authorized for (enabled + permitted only).
Handlers must still scope every query to ctx.business_ids /
ctx.business_id; the registry never widens access.
"""
from dataclasses import dataclass, field
from typing import Callable

# Catalog groups (docs/MCP.md section 3.1-3.10) in display order.
GROUPS = [
    ("reporting", "Reporting / analytics"),
    ("contacts", "Contacts / companies"),
    ("deals", "Deals / pipelines / products"),
    ("email", "Email campaigns / sequences / templates"),
    ("inbox", "Inbox"),
    ("automations", "Automations"),
    ("finance", "Finance"),
    ("projects", "Projects / tasks / calendar / booking"),
    ("admin", "Settings / admin"),
    ("system", "System"),
]
GROUP_LABELS = dict(GROUPS)
# Admin/system groups default OFF (docs/MCP.md section 7.2).
GROUP_DEFAULT_ENABLED = {name: name not in ("admin", "system")
                         for name, _ in GROUPS}

TIERS = ("auto", "confirm", "admin-only")
TIER_RANK = {tier: rank for rank, tier in enumerate(TIERS)}


class ToolError(Exception):
    """Structured tool failure (docs/MCP.md section 2.7 error codes).
    Lives here so tool modules can raise it without importing
    mcp_service (which imports this registry)."""

    def __init__(self, code, message, status=403, details=None):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.details = details or {}


@dataclass
class ToolContext:
    db: object
    source: str  # mcp_external | chatbot
    user_id: str | None = None
    api_key_id: str | None = None
    business_id: str | None = None  # bound/selected/target business
    business_ids: list = field(default_factory=list)  # authorized set
    roles: dict = field(default_factory=dict)  # business_id -> role
    # API-key scopes (None = user credential, permission-based). Handlers
    # use this for secondary-permission redaction (e.g. finance figures
    # inside a business.view tool need finance.view scope AND role).
    scopes: set | None = None
    # Acting human: the user, or the API key's owner (mailbox/template
    # ownership checks resolve against this person).
    actor_user_id: str | None = None
    dry_run: bool = False
    idempotency_key: str | None = None


@dataclass
class ToolDef:
    name: str
    group: str
    read_write: str  # read | write
    scope: str  # CRM permission, e.g. "business.view" (crm: prefix on keys)
    approval_tier: str  # catalog default tier
    tier_floor: str  # admin can raise, never lower below this
    default_enabled: bool
    description: str
    input_schema: dict
    handler: Callable
    scopes: tuple = ()  # extra required permissions beyond `scope`
    # Optional read-only preview for dry_run / confirm-tier calls. Runs
    # inside a savepoint that is always rolled back, so even a buggy
    # preview cannot write (docs/MCP.md section 2.6).
    preview_handler: Callable | None = None
    # Per-tool rate cap (per minute, per credential); bulk tools use 2.
    rate_limit_per_minute: int | None = None
    # Rate-limit class override (P3 send/launch/enroll tools: "send",
    # 5/min per docs/MCP.md section 2.5).
    rate_class_override: str | None = None
    # Send/launch/enroll tools require an idempotency key; the server
    # generates + echoes one when omitted (section 2.5).
    require_idempotency: bool = False
    # Dual-mode tools (crm_exit_reasons read in P1, write in P2): when
    # args["action"] is one of write_actions the write scope/tier floor
    # apply instead of the read ones. Listing shows the tool if either
    # mode is authorized; execution checks the mode actually requested.
    write_actions: tuple = ()
    write_scope: str | None = None
    write_tier: str | None = None
    write_tier_floor: str | None = None
    # Result carries a newly-created secret shown exactly once (P6 API
    # key / webhook secret). mcp_service strips it from the stored
    # idempotency response and chat_service strips it from persisted
    # history + anything sent to the LLM.
    sensitive_result: bool = False

    def is_write_mode(self, args: dict | None) -> bool:
        if self.read_write == "write":
            return True
        return bool(self.write_actions and args
                    and args.get("action") in self.write_actions)

    def required_permissions_for(self, args: dict | None = None) -> tuple:
        if self.write_actions and args is not None \
                and args.get("action") in self.write_actions:
            return (self.write_scope or self.scope, *self.scopes)
        return (self.scope, *self.scopes)

    @property
    def required_permissions(self) -> tuple:
        return (self.scope, *self.scopes)

    def tier_for(self, args: dict | None = None) -> str:
        if self.write_actions and args is not None \
                and args.get("action") in self.write_actions:
            return self.write_tier or "confirm"
        return self.approval_tier

    def tier_floor_for(self, args: dict | None = None) -> str:
        if self.write_actions and args is not None \
                and args.get("action") in self.write_actions:
            return self.write_tier_floor or self.write_tier or "confirm"
        return self.tier_floor

    def rate_class_for(self, args: dict | None = None) -> str:
        if self.rate_class_override:
            return self.rate_class_override
        if self.rate_limit_per_minute:
            return "bulk"
        return "write" if self.is_write_mode(args) else "read"

    @property
    def rate_class(self) -> str:
        return self.rate_class_for(None)


REGISTRY: dict[str, ToolDef] = {}


def register_tool(*, name, group, read_write, scope, approval_tier="auto",
                  tier_floor=None, default_enabled=True, description,
                  input_schema, handler, scopes=(), preview_handler=None,
                  rate_limit_per_minute=None, write_actions=(),
                  write_scope=None, write_tier=None, write_tier_floor=None,
                  rate_class_override=None, require_idempotency=False,
                  sensitive_result=False):
    """Register one tool. Duplicate names / unknown group / bad tier are
    programming errors and fail loudly at import time."""
    if name in REGISTRY:
        raise ValueError(f"Duplicate MCP tool registration: {name}")
    if group not in GROUP_LABELS:
        raise ValueError(f"Unknown MCP tool group: {group}")
    if read_write not in ("read", "write"):
        raise ValueError(f"read_write must be read|write: {name}")
    floor = tier_floor or approval_tier
    if approval_tier not in TIER_RANK or floor not in TIER_RANK:
        raise ValueError(f"Unknown approval tier for {name}")
    if TIER_RANK[floor] > TIER_RANK[approval_tier]:
        raise ValueError(f"tier_floor above default tier for {name}")
    if write_tier is not None and write_tier not in TIER_RANK:
        raise ValueError(f"Unknown write tier for {name}")
    if write_tier_floor is not None and write_tier_floor not in TIER_RANK:
        raise ValueError(f"Unknown write tier floor for {name}")
    if write_actions and not write_scope:
        raise ValueError(f"write_actions without write_scope for {name}")
    tool = ToolDef(name=name, group=group, read_write=read_write,
                   scope=scope, approval_tier=approval_tier,
                   tier_floor=floor, default_enabled=default_enabled,
                   description=description, input_schema=input_schema,
                   handler=handler, scopes=tuple(scopes),
                   preview_handler=preview_handler,
                   rate_limit_per_minute=rate_limit_per_minute,
                   write_actions=tuple(write_actions),
                   write_scope=write_scope, write_tier=write_tier,
                   write_tier_floor=write_tier_floor,
                   rate_class_override=rate_class_override,
                   require_idempotency=require_idempotency,
                   sensitive_result=sensitive_result)
    REGISTRY[name] = tool
    return tool


def get_tool(name: str) -> ToolDef | None:
    return REGISTRY.get(name)


def all_tools() -> list[ToolDef]:
    order = {name: i for i, (name, _) in enumerate(GROUPS)}
    return sorted(REGISTRY.values(),
                  key=lambda t: (order[t.group], t.name))


def mcp_tool_definition(tool: ToolDef) -> dict:
    """MCP tools/list entry."""
    return {"name": tool.name, "description": tool.description,
            "inputSchema": tool.input_schema}


def openai_tool_definition(tool: ToolDef) -> dict:
    """OpenRouter/OpenAI function-calling definition (chatbot)."""
    return {"type": "function",
            "function": {"name": tool.name,
                         "description": tool.description,
                         "parameters": tool.input_schema}}


# ------------------------------------------------------------ proof tools
def _crm_health(ctx: ToolContext, args: dict) -> dict:
    from sqlalchemy import text
    from .config import get_settings
    cfg = get_settings()
    db_ok = True
    try:
        ctx.db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded",
            "database": "ok" if db_ok else "error",
            "ai_configured": bool(cfg.openrouter_api_key),
            "email_configured": bool(cfg.smtp_host),
            "business_ids": list(ctx.business_ids)}


def _crm_list_businesses(ctx: ToolContext, args: dict) -> dict:
    from .models import Business
    wanted = args.get("business_id")
    ids = [b for b in ctx.business_ids
           if not wanted or wanted == "all" or b == wanted]
    rows = (ctx.db.query(Business).filter(Business.id.in_(ids),
                                          Business.deleted_at.is_(None))
            .order_by(Business.name).all()) if ids else []
    items = [{"id": b.id, "name": b.name, "slug": b.slug,
              "currency": b.currency, "timezone": b.timezone,
              "status": b.status, "role": ctx.roles.get(b.id)}
             for b in rows]
    return {"items": items, "total": len(items)}


_BUSINESS_ID_PROP = {
    "type": "string",
    "description": "Business id to scope to (or 'all' where supported). "
                   "API keys are bound to one business and reject others.",
}

register_tool(
    name="crm_health", group="system", read_write="read",
    scope="business.view", approval_tier="auto", default_enabled=False,
    description="CRM health: database status and whether AI/email are "
                "configured (no secrets).",
    input_schema={"type": "object", "properties": {
        "business_id": _BUSINESS_ID_PROP},
        "additionalProperties": False},
    handler=_crm_health)

register_tool(
    name="crm_list_businesses", group="admin", read_write="read",
    scope="business.view", approval_tier="auto", default_enabled=False,
    description="Businesses the caller can access, with their role in each. "
                "API keys only ever see their bound business.",
    input_schema={"type": "object", "properties": {
        "business_id": _BUSINESS_ID_PROP},
        "additionalProperties": False},
    handler=_crm_list_businesses)


# P1 read-only + P2/P3/P4/P5 write + P6 admin/system tools register
# themselves on import (one registry for external MCP + chatbot).
# Imported last: the modules import register_tool/ToolContext from
# here, defined above.
from . import mcp_tools_read as _mcp_tools_read  # noqa: E402,F401
from . import mcp_tools_write as _mcp_tools_write  # noqa: E402,F401
from . import mcp_tools_email as _mcp_tools_email  # noqa: E402,F401
from . import mcp_tools_automations as _mcp_tools_automations  # noqa: E402,F401
from . import mcp_tools_finance_projects as _mcp_tools_finance_projects  # noqa: E402,F401
from . import mcp_tools_admin as _mcp_tools_admin  # noqa: E402,F401
