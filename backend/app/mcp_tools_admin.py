"""MCP P6: admin/system tools (docs/MCP.md sections 3.9-3.10,
docs/MCP-PROMPTS.md P6) - 13 tools, ALL admin-only tier with an
admin-only floor and default_enabled=False.

Catalogue note: the 12 remaining catalog tools plus one meta tool
added in P6, ``crm_mcp_settings`` (get/toggle MCP settings + tools),
because the owner asked for MCP control via MCP itself. That reverses
the earlier "control plane is UI/API only" rule for this one tool: it
is default OFF, admin-only (owner/admin user JWT; API keys can never
satisfy it), confirm-previewed, tier floors still enforced, and every
change audited - the same guardrails as Settings -> MCP.

Security contract (stricter than the original catalog rows, which had
auto-tier reads): every P6 tool - reads included - is admin-only, so
an API key caller is rejected (and the tool is unlisted for keys and
non-admin users, see mcp_service.can_satisfy_tier) and a manager/
sales/etc. user is rejected even though some hold the underlying
permission. Secrets are never returned except a newly created API
key / webhook signing secret, shown exactly once in the confirmed
result: previews never generate one, audit/usage args are redacted,
the stored idempotency response strips it (replay = metadata only),
and the chatbot strips it from history/LLM context, surfacing it only
in the direct response to the confirming admin.

Thin adapter rule: handlers reuse the existing services/serializers
(api_service key/webhook generation + serializers, email_connections
visibility/serializers/DNS/test, ai_service task-config cleaning,
admin_logs filtered query, mcp_service toggle resolution) so rules
match REST. Handlers never commit - mcp_service owns the transaction,
confirm/dry-run preview savepoint rollback, idempotency, toggles,
scopes, tiers, rate limits, usage + audit. Previews validate and
count only: they never send invite email, test an email connection,
run DNS, or mint a secret.

Scoping: a handler only ever touches businesses where the caller is
owner/admin (ctx.roles), even if ctx.business_ids also contains a
business where they are merely manager. Global rows (audit/admin
logs with no business) are visible to an owner/admin; another
business's rows never are.
"""
import base64
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_

from . import ai_service
from .api_service import (API_SCOPES, WEBHOOK_EVENTS, expand_scopes,
                          generate_api_key, generate_webhook_secret,
                          serialize_api_key, serialize_webhook,
                          validate_ip_allowlist, validate_webhook_events,
                          validate_webhook_url)
from .audit import audit
from .config import get_settings
from .email_connections_service import (assignment_dict, assignments_of,
                                        connection_dict, connection_visible,
                                        dns_check, identity_dict,
                                        identity_visible, send_system_email,
                                        sync_connection_shadows,
                                        system_identity, test_connection)
from .mcp_registry import (GROUP_LABELS, TIER_RANK, ToolContext, ToolError,
                           all_tools, get_tool, register_tool)
from .models import (ActionToken, ApiKey, AuditLog, AutomationEnrollment,
                     AutomationRun, Business, CampaignRecipient, EmailJob,
                     EmailConnection, EmailIdentity, ImportJob, Membership,
                     SequenceEnrollment, SystemLog, SystemLogSettings, User,
                     WebhookDelivery,
                     WebhookSubscription)
from .permissions import ROLES, has_permission
from .security import hash_token, new_opaque_token
from .system_log_service import redact_context, redact_text

ADMIN_ROLES = ("owner", "admin")
MAX_LIMIT = 200
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SLUG_RE = re.compile(r"^[a-z0-9-]+$")
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


# ------------------------------------------------------------ validation
def _bad(message, status=422, details=None):
    return ToolError("validation_failed", message, status=status,
                     details=details or {})


def _not_found(label="Record"):
    return ToolError("not_found", f"{label} not found", status=404)


def _forbidden(message):
    return ToolError("forbidden_permission", message, status=403)


def _str(args, key, max_len=500, required=False):
    value = args.get(key)
    if value is None:
        if required:
            raise _bad(f"{key} is required")
        return None
    if not isinstance(value, str) or len(value) > max_len:
        raise _bad(f"{key} must be a string of at most {max_len} chars")
    value = value.strip()
    if required and not value:
        raise _bad(f"{key} is required")
    return value or None


def _int(args, key, default=None, lo=None, hi=None, required=False):
    value = args.get(key, default)
    if value is None:
        if required:
            raise _bad(f"{key} is required")
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _bad(f"{key} must be an integer")
    if lo is not None and value < lo:
        raise _bad(f"{key} must be >= {lo}")
    if hi is not None and value > hi:
        raise _bad(f"{key} must be <= {hi}")
    return value


def _bool(args, key, default=False):
    value = args.get(key, default)
    if not isinstance(value, bool):
        raise _bad(f"{key} must be a boolean")
    return value


def _enum(args, key, allowed, default=None, required=False):
    value = args.get(key, default)
    if value is None and required:
        raise _bad(f"{key} is required")
    if value is not None and value not in allowed:
        raise _bad(f"{key} must be one of {sorted(allowed)}")
    return value


def _str_list(args, key, max_items=100):
    value = args.get(key)
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) > max_items
            or any(not isinstance(v, str) or not v.strip() for v in value)):
        raise _bad(f"{key} must be a list of at most {max_items} "
                   "non-empty strings")
    return list(dict.fromkeys(v.strip() for v in value))


def _obj(args, key):
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _bad(f"{key} must be an object")
    return value


def _parse_dt(value, key):
    if value is None:
        return None
    if not isinstance(value, str):
        raise _bad(f"{key} must be an ISO-8601 datetime string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise _bad(f"{key} must be an ISO-8601 datetime")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(
        tzinfo=timezone.utc)


def _iso(dt):
    return _aware(dt).isoformat() if dt else None


def _now():
    return datetime.now(timezone.utc)


def _page_args(args):
    limit = min(_int(args, "limit", 50, lo=1) or 50, MAX_LIMIT)
    cursor = args.get("cursor")
    offset = 0
    if cursor:
        try:
            offset = int(base64.urlsafe_b64decode(
                str(cursor).encode()).decode())
            if offset < 0:
                raise ValueError
        except Exception:
            raise _bad("cursor is invalid")
    return limit, offset


def _paged(items, total, limit, offset, **extra):
    next_cursor = None
    if offset + limit < total:
        next_cursor = base64.urlsafe_b64encode(
            str(offset + limit).encode()).decode()
    return {"items": items, "next_cursor": next_cursor,
            "total_estimate": total, "total": total, "limit": limit,
            **extra}


def _page_query(query, args, serialize):
    limit, offset = _page_args(args)
    total = query.count()
    rows = query.offset(offset).limit(limit).all()
    return _paged(serialize(rows), total, limit, offset)


# ------------------------------------------------------------ scoping
def _admin_ids(ctx: ToolContext) -> list:
    """Businesses the caller actually admins, within the authorized
    set. This is the hard boundary for every P6 handler."""
    return [bid for bid in ctx.business_ids
            if ctx.roles.get(bid) in ADMIN_ROLES]


def _actor_role(ctx, business_id):
    return ctx.roles.get(business_id)


def _one_business(ctx: ToolContext) -> str:
    """Exactly one admin business: the selected one, or the only one
    the caller admins. 'all'/several without a selection is an error
    for writes that act on one business."""
    admin = _admin_ids(ctx)
    if ctx.business_id and ctx.business_id in admin:
        return ctx.business_id
    if ctx.business_id and ctx.business_id in ctx.business_ids:
        raise _forbidden(
            "This tool requires owner/admin in the selected business.")
    if len(admin) == 1:
        return admin[0]
    if not admin:
        raise _forbidden("This tool requires owner/admin.")
    raise _bad("business_id is required: this action applies to "
               "exactly one business you admin")


def _business(ctx, business_id):
    row = ctx.db.query(Business).filter(
        Business.id == business_id,
        Business.deleted_at.is_(None)).first()
    if row is None or business_id not in _admin_ids(ctx):
        raise _not_found("Business")
    return row


def _audit(ctx, business_id, action, entity_type, entity_id=None,
           details=None):
    audit(ctx.db, business_id=business_id, actor_id=ctx.actor_user_id,
          action=action, entity_type=entity_type, entity_id=entity_id,
          details={"via": ctx.source, **(details or {})})
    ctx.db.flush()


def _business_item(ctx, business):
    return {"id": business.id, "name": business.name,
            "slug": business.slug, "color": business.color,
            "currency": business.currency,
            "timezone": business.timezone, "status": business.status,
            "role": ctx.roles.get(business.id),
            "created_at": _iso(business.created_at)}


# ------------------------------------------------------------ schemas
def _s(desc):
    return {"type": "string", "description": desc}


def _i(desc):
    return {"type": "integer", "description": desc}


def _b(desc):
    return {"type": "boolean", "description": desc}


def _arr(desc):
    return {"type": "array", "description": desc,
            "items": {"type": "string"}}


_BID = {"business_id": _s(
    "Business id you admin (required when you admin several and the "
    "action applies to one). API keys can never call P6 tools.")}
_PAGE = {"limit": _i("Page size (default 50, max 200)."),
         "cursor": _s("Pagination cursor from a previous response.")}


def _reg(name, group, scope, description, properties, handler, preview,
         read_write="read", write_actions=(), write_scope=None,
         sensitive=False, idempotent=False):
    register_tool(
        name=name, group=group, read_write=read_write, scope=scope,
        approval_tier="admin-only", tier_floor="admin-only",
        default_enabled=False, description=description,
        input_schema={"type": "object",
                      "properties": {**_BID, **properties},
                      "additionalProperties": False},
        handler=handler, preview_handler=preview,
        write_actions=tuple(write_actions),
        write_scope=write_scope or (scope if write_actions else None),
        write_tier="admin-only" if write_actions else None,
        write_tier_floor="admin-only" if write_actions else None,
        sensitive_result=sensitive, require_idempotency=idempotent)


# ================================================================ businesses
def _business_plan(ctx, args):
    action = _enum(args, "action", {"get", "create", "update"},
                   default="get")
    if action == "get":
        ids = _admin_ids(ctx)
        if ctx.business_id:
            ids = [b for b in ids if b == ctx.business_id]
        return {"action": action, "business_ids": ids}
    if action == "create":
        name = _str(args, "name", 200, required=True)
        slug = _str(args, "slug", 100) or re.sub(
            r"[^a-z0-9]+", "-", name.lower()).strip("-")
        if not slug or not _SLUG_RE.match(slug):
            raise _bad("slug must match ^[a-z0-9-]+$")
        color = _str(args, "color", 7) or "#00B14F"
        if not _COLOR_RE.match(color):
            raise _bad("color must be #RRGGBB")
        currency = (_str(args, "currency", 3) or "EUR").upper()
        if len(currency) != 3 or not currency.isalpha():
            raise _bad("currency must be a 3-letter code")
        tz = _str(args, "timezone", 64) or "Europe/Budapest"
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            raise _bad(f"Unknown timezone: {tz}")
        if args.get("status") not in (None, "active"):
            raise _bad("A new business starts active; status cannot "
                       "be set on create")
        if ctx.db.query(Business).filter_by(slug=slug).first():
            raise ToolError("idempotency_conflict",
                            "Business slug already exists", status=409)
        # Creating requires an existing owner/admin membership as the
        # gate (admin-only tier); the creator becomes owner, exactly
        # like REST create. No defaults are seeded, matching REST.
        if not _admin_ids(ctx):
            raise _forbidden("This tool requires owner/admin.")
        return {"action": action, "name": name, "slug": slug,
                "color": color, "currency": currency, "timezone": tz}
    business_id = _one_business(ctx)
    business = _business(ctx, business_id)
    changes = {}
    if "name" in args:
        changes["name"] = _str(args, "name", 200, required=True)
    if "color" in args:
        color = _str(args, "color", 7, required=True)
        if not _COLOR_RE.match(color):
            raise _bad("color must be #RRGGBB")
        changes["color"] = color
    if "currency" in args:
        currency = _str(args, "currency", 3, required=True).upper()
        if len(currency) != 3 or not currency.isalpha():
            raise _bad("currency must be a 3-letter code")
        changes["currency"] = currency
    if "timezone" in args:
        tz = _str(args, "timezone", 64, required=True)
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            raise _bad(f"Unknown timezone: {tz}")
        changes["timezone"] = tz
    if "status" in args:
        changes["status"] = _enum(args, "status",
                                   {"active", "archived"}, required=True)
    if "slug" in args:
        raise _bad("slug cannot be changed (same as REST)")
    if not changes:
        raise _bad("Provide at least one field to update")
    return {"action": action, "business": business, "changes": changes}


def _business_preview(ctx, args):
    plan = _business_plan(ctx, args)
    if plan["action"] == "get":
        return {"action": "get", "business_ids": plan["business_ids"],
                "count": len(plan["business_ids"])}
    if plan["action"] == "create":
        return {"action": "create",
                "proposed": {k: plan[k] for k in
                             ("name", "slug", "color", "currency",
                              "timezone")},
                "creator_role": "owner",
                "note": "No pipelines/defaults are seeded, matching "
                        "REST business creation."}
    business = plan["business"]
    return {"action": "update", "business_id": business.id,
            "current": _business_item(ctx, business),
            "changes": plan["changes"]}


def _business_settings(ctx, args):
    plan = _business_plan(ctx, args)
    if plan["action"] == "get":
        rows = (ctx.db.query(Business)
                .filter(Business.id.in_(plan["business_ids"]),
                        Business.deleted_at.is_(None))
                .order_by(Business.name).all()) \
            if plan["business_ids"] else []
        items = [_business_item(ctx, b) for b in rows]
        return {"items": items, "total": len(items)}
    if plan["action"] == "create":
        business = Business(name=plan["name"], slug=plan["slug"],
                            color=plan["color"],
                            currency=plan["currency"],
                            timezone=plan["timezone"])
        ctx.db.add(business); ctx.db.flush()
        ctx.db.add(Membership(user_id=ctx.actor_user_id,
                              business_id=business.id, role="owner"))
        _audit(ctx, business.id, "business.create", "business",
               business.id, {"slug": business.slug})
        item = _business_item(ctx, business)
        item["role"] = "owner"
        return {"created": True, "business": item}
    business = plan["business"]
    for key, value in plan["changes"].items():
        setattr(business, key, value)
    ctx.db.flush()
    _audit(ctx, business.id, "business.update", "business", business.id,
           {"fields": sorted(plan["changes"])})
    return {"updated": True, "business": _business_item(ctx, business)}


_reg("crm_business_settings", "admin", "settings.edit",
     "Business settings for businesses you admin. action=get lists "
     "them (see also crm_list_businesses); action=create creates a "
     "business (you become owner, slug unique, no defaults seeded); "
     "action=update edits name/color/currency/timezone/status of one "
     "business. Admin-only, default off.",
     {"action": {"type": "string", "enum": ["get", "create", "update"]},
      "name": _s("Business name (create/update)."),
      "slug": _s("Slug (create only; derived from name if omitted)."),
      "color": _s("Hex color #RRGGBB."),
      "currency": _s("3-letter currency code."),
      "timezone": _s("IANA timezone, e.g. Europe/Budapest."),
      "status": {"type": "string", "enum": ["active", "archived"]}},
     _business_settings, _business_preview,
     write_actions=("create", "update"), idempotent=True)


# ================================================================ users
def _users_query(ctx, args):
    ids = _admin_ids(ctx)
    if ctx.business_id:
        ids = [b for b in ids if b == ctx.business_id]
    query = (ctx.db.query(Membership, User, Business)
             .join(User, User.id == Membership.user_id)
             .join(Business, Business.id == Membership.business_id)
             .filter(Membership.business_id.in_(ids),
                     Business.deleted_at.is_(None)))
    role = _enum(args, "role", set(ROLES))
    if role:
        query = query.filter(Membership.role == role)
    search = _str(args, "search", 200)
    if search:
        like = f"%{search.lower()}%"
        query = query.filter(or_(func.lower(User.name).like(like),
                                 func.lower(User.email).like(like)))
    return ids, query.order_by(Business.name, User.name)


def _list_users_preview(ctx, args):
    ids, query = _users_query(ctx, args)
    return {"business_ids": ids, "member_count": query.count()}


def _list_users(ctx, args):
    ids, query = _users_query(ctx, args)

    def serialize(rows):
        return [{"membership_id": m.id, "user_id": u.id, "name": u.name,
                 "email": u.email, "is_active": u.is_active,
                 "business_id": b.id, "business_name": b.name,
                 "role": m.role,
                 "permissions": sorted(
                     p for p in ("business.view", "settings.edit",
                                 "users.manage", "finance.view",
                                 "finance.edit", "api_keys.manage",
                                 "ai.manage", "audit.view")
                     if has_permission(m.role, p)),
                 "member_since": _iso(m.created_at)}
                for m, u, b in rows]

    out = _page_query(query, args, serialize)
    if _bool(args, "include_invites", default=True) and ids:
        invites = (ctx.db.query(ActionToken)
                   .filter(ActionToken.kind == "invite",
                           ActionToken.business_id.in_(ids),
                           ActionToken.used_at.is_(None),
                           ActionToken.expires_at > _now())
                   .order_by(ActionToken.created_at.desc()).all())
        out["pending_invites"] = [
            {"email": t.email, "role": t.role,
             "business_id": t.business_id,
             "invited_by": t.invited_by,
             "expires_at": _iso(t.expires_at)} for t in invites]
    out["roles"] = list(ROLES)
    return out


_reg("crm_list_users", "admin", "users.manage",
     "Team members + per-business roles for businesses you admin, "
     "plus pending invites (never invite tokens). Filter by role/"
     "search. Admin-only, default off.",
     {**_PAGE, "search": _s("Name/email text."),
      "role": {"type": "string", "enum": list(ROLES)},
      "include_invites": _b("Include pending invites (default true).")},
     _list_users, _list_users_preview)


def _user_role_plan(ctx, args):
    action = _enum(args, "action",
                   {"invite", "change_role", "remove"}, required=True)
    business_id = _one_business(ctx)
    business = _business(ctx, business_id)
    actor_role = _actor_role(ctx, business_id)
    if action == "invite":
        email = (_str(args, "email", 320, required=True) or "").lower()
        if not _EMAIL_RE.match(email):
            raise _bad("email must be a valid email address")
        role = _enum(args, "role",
                     {"admin", "manager", "sales", "team", "finance",
                      "viewer"}, required=True)
        existing = ctx.db.query(User).filter_by(email=email).first()
        if existing and ctx.db.query(Membership).filter_by(
                user_id=existing.id, business_id=business_id).first():
            raise ToolError("idempotency_conflict",
                            "User is already a member", status=409)
        return {"action": action, "business": business, "email": email,
                "role": role, "existing_user": existing}
    membership_id = _str(args, "membership_id", 64)
    user_id = _str(args, "user_id", 64)
    if not membership_id and not user_id:
        raise _bad("membership_id or user_id is required")
    query = ctx.db.query(Membership).filter_by(business_id=business_id)
    target = query.filter_by(id=membership_id).first() \
        if membership_id else query.filter_by(user_id=user_id).first()
    if target is None:
        raise _not_found("Member")
    if target.user_id == ctx.actor_user_id:
        raise _bad("You cannot change or remove your own membership "
                   "via MCP (lockout protection)")
    if target.role == "owner" and actor_role != "owner":
        raise _forbidden("Only an owner can change or remove an owner.")
    owners = ctx.db.query(Membership).filter_by(
        business_id=business_id, role="owner").count()
    if action == "remove":
        if target.role == "owner" and owners <= 1:
            raise _bad("Cannot remove the last owner")
        return {"action": action, "business": business,
                "target": target}
    role = _enum(args, "role", set(ROLES), required=True)
    if role == "owner" and actor_role != "owner":
        raise _forbidden("Only an owner can grant owner role")
    if target.role == "owner" and role != "owner" and owners <= 1:
        raise _bad("Cannot demote the last owner")
    return {"action": action, "business": business, "target": target,
            "role": role}


def _member_item(ctx, membership):
    user = ctx.db.get(User, membership.user_id)
    return {"membership_id": membership.id,
            "user_id": membership.user_id,
            "name": user.name if user else None,
            "email": user.email if user else None,
            "business_id": membership.business_id,
            "role": membership.role}


def _manage_user_preview(ctx, args):
    plan = _user_role_plan(ctx, args)
    business = plan["business"]
    if plan["action"] == "invite":
        configured = bool(system_identity(ctx.db)
                          or get_settings().smtp_host)
        return {"action": "invite", "business_id": business.id,
                "business_name": business.name, "email": plan["email"],
                "role": plan["role"],
                "existing_user": bool(plan["existing_user"]),
                "effect": "adds existing user as member immediately"
                          if plan["existing_user"] else
                          "creates a 7-day invite token (never "
                          "returned) and emails the accept link",
                "email_delivery_configured": configured}
    target = plan["target"]
    return {"action": plan["action"], "business_id": business.id,
            "business_name": business.name,
            "member": _member_item(ctx, target),
            "new_role": plan.get("role")}


def _manage_user_role(ctx, args):
    plan = _user_role_plan(ctx, args)
    business = plan["business"]
    if plan["action"] == "invite":
        existing = plan["existing_user"]
        if existing:
            membership = Membership(user_id=existing.id,
                                    business_id=business.id,
                                    role=plan["role"])
            ctx.db.add(membership); ctx.db.flush()
            _audit(ctx, business.id, "member.add_existing", "user",
                   existing.id, {"role": plan["role"]})
            return {"ok": True, "added_existing_user": True,
                    "member": _member_item(ctx, membership)}
        token = new_opaque_token()
        ctx.db.add(ActionToken(
            kind="invite", email=plan["email"],
            token_hash=hash_token(token), business_id=business.id,
            role=plan["role"], invited_by=ctx.actor_user_id,
            expires_at=_now() + timedelta(days=7)))
        ctx.db.flush()
        _audit(ctx, business.id, "member.invite", "invite", None,
               {"email": plan["email"], "role": plan["role"]})
        # Token goes only into the invite email, never the result or
        # logs. With no system identity/SMTP configured we do not call
        # the dev-log fallback (it would print the link); the invite
        # row exists and delivery is reported honestly.
        delivery = "not_configured"
        if system_identity(ctx.db) or get_settings().smtp_host:
            try:
                used_system = send_system_email(
                    ctx.db, plan["email"],
                    "You are invited to Agency CRM",
                    "Accept your invite (valid 7 days): "
                    f"{get_settings().frontend_url}/accept-invite"
                    f"?token={token}")
                delivery = "sent_system_identity" if used_system \
                    else "sent_smtp"
            except Exception:
                delivery = "failed"
        return {"ok": True, "added_existing_user": False,
                "email": plan["email"], "role": plan["role"],
                "business_id": business.id,
                "email_delivery": delivery,
                "note": "Invite token is only in the email; it is "
                        "never returned by this tool."}
    target = plan["target"]
    if plan["action"] == "remove":
        item = _member_item(ctx, target)
        _audit(ctx, business.id, "member.remove", "membership",
               target.id, {"role": target.role})
        ctx.db.delete(target); ctx.db.flush()
        return {"ok": True, "removed": item}
    old_role = target.role
    target.role = plan["role"]
    ctx.db.flush()
    _audit(ctx, business.id, "member.role_change", "membership",
           target.id, {"old_role": old_role, "role": plan["role"]})
    return {"ok": True, "member": _member_item(ctx, target),
            "old_role": old_role}


_reg("crm_manage_user_role", "admin", "users.manage",
     "Invite a user (existing user added immediately; new user gets a "
     "7-day emailed invite, token never returned), change a member's "
     "role, or remove a membership - one business you admin. Last "
     "owner and self-change/remove are blocked; only an owner grants "
     "owner. Admin-only, default off.",
     {"action": {"type": "string",
                 "enum": ["invite", "change_role", "remove"]},
      "email": _s("Invitee email (invite)."),
      "role": {"type": "string", "enum": list(ROLES)},
      "membership_id": _s("Membership id (change_role/remove)."),
      "user_id": _s("User id (change_role/remove alternative).")},
     _manage_user_role, _manage_user_preview, read_write="write",
     idempotent=True)


# ================================================================ email health
def _email_visible(ctx):
    admin = set(_admin_ids(ctx))
    if ctx.business_id:
        admin &= {ctx.business_id}
    connections = [c for c in ctx.db.query(EmailConnection).filter(
        EmailConnection.deleted_at.is_(None))
        .order_by(EmailConnection.created_at).all()
        if connection_visible(ctx.db, c, admin)]
    identities = [i for i in ctx.db.query(EmailIdentity).filter(
        EmailIdentity.deleted_at.is_(None))
        .order_by(EmailIdentity.created_at).all()
        if identity_visible(ctx.db, i, admin)]
    return admin, connections, identities


def _connection_item(conn):
    item = connection_dict(conn)
    # Usernames are credential-adjacent; has_* booleans are enough.
    for key in ("username", "imap_username"):
        item.pop(key, None)
    if item.get("health_message"):
        item["health_message"] = redact_text(item["health_message"])
    return item


def _identity_item(ctx, ident, admin):
    item = identity_dict(ctx.db, ident, admin)
    item.pop("signature", None)
    return item


def _email_plan(ctx, args):
    action = _enum(args, "action",
                   {"status", "dns_check", "test_connection"},
                   default="status")
    admin, connections, identities = _email_visible(ctx)
    if action == "status":
        return {"action": action, "admin": admin,
                "connections": connections, "identities": identities}
    if action == "dns_check":
        identity_id = _str(args, "identity_id", 64, required=True)
        ident = next((i for i in identities if i.id == identity_id),
                     None)
        if ident is None:
            raise _not_found("Email identity")
        return {"action": action, "admin": admin, "identity": ident,
                "selector": _str(args, "selector", 80)}
    connection_id = _str(args, "connection_id", 64, required=True)
    conn = next((c for c in connections if c.id == connection_id), None)
    if conn is None:
        raise _not_found("Email connection")
    ident = None
    identity_id = _str(args, "identity_id", 64)
    if identity_id:
        ident = next((i for i in identities if i.id == identity_id),
                     None)
        if ident is None:
            raise _not_found("Email identity")
        if ident.connection_id != conn.id:
            raise _bad("Identity does not belong to this connection")
    return {"action": action, "admin": admin, "connection": conn,
            "identity": ident}


def _email_preview(ctx, args):
    plan = _email_plan(ctx, args)
    if plan["action"] == "status":
        return {"action": "status",
                "business_ids": sorted(plan["admin"]),
                "connection_count": len(plan["connections"]),
                "identity_count": len(plan["identities"]),
                "note": "Status/health only; credentials are never "
                        "returned (has_* booleans only)."}
    if plan["action"] == "dns_check":
        ident = plan["identity"]
        return {"action": "dns_check", "identity_id": ident.id,
                "from_email": ident.from_email,
                "domain": ident.from_email.split("@")[-1],
                "note": "Runs SPF/DKIM/DMARC DNS lookups on confirm; "
                        "preview performs no network access."}
    conn = plan["connection"]
    return {"action": "test_connection", "connection_id": conn.id,
            "name": conn.name, "provider": conn.provider,
            "host": conn.host, "imap_host": conn.imap_host,
            "note": "Connects to SMTP/SES (+ IMAP if configured) on "
                    "confirm and updates stored health; preview "
                    "performs no network access."}


def _email_status(ctx, args):
    plan = _email_plan(ctx, args)
    if plan["action"] == "dns_check":
        return {"identity_id": plan["identity"].id,
                "dns": dns_check(plan["identity"], plan["selector"])}
    if plan["action"] == "test_connection":
        conn, ident = plan["connection"], plan["identity"]
        try:
            test_connection(conn, ident)
            conn.health_status, conn.health_message = \
                "ok", "Connection OK"
            ok, message = True, "Connection OK"
        except Exception as exc:
            conn.health_status = "error"
            conn.health_message = redact_text(str(exc))[:500]
            ok, message = False, conn.health_message
        conn.last_checked_at = _now()
        for row in ctx.db.query(EmailIdentity).filter_by(
                connection_id=conn.id).all():
            row.health_status = conn.health_status
        ctx.db.flush()
        sync_connection_shadows(ctx.db, conn)
        _audit(ctx, None, "email.connection_tested",
               "email_connection", conn.id, {"ok": ok})
        return {"ok": ok, "message": message,
                "health_status": conn.health_status,
                "connection": _connection_item(conn)}
    admin = plan["admin"]
    identities = plan["identities"]
    assignments = [a for ident in identities
                   for a in assignments_of(ctx.db, ident.id)
                   if a.business_id in admin]
    coverage = {}
    for bid in sorted(admin):
        rows = [a for a in assignments if a.business_id == bid]
        coverage[bid] = {
            "campaign_identities":
                len({a.identity_id for a in rows if a.can_campaign}),
            "inbox_identities":
                len({a.identity_id for a in rows if a.can_inbox}),
            "transactional_identities":
                len({a.identity_id for a in rows if a.can_transactional}),
            "has_default_campaign":
                any(a.is_default_campaign for a in rows),
            "has_default_transactional":
                any(a.is_default_transactional for a in rows)}
    system = next((i for i in identities if i.is_system), None)
    health = {}
    for conn in plan["connections"]:
        health[conn.health_status] = health.get(conn.health_status,
                                                0) + 1
    return {
        "connections": [_connection_item(c)
                        for c in plan["connections"]],
        "identities": [_identity_item(ctx, i, admin)
                       for i in identities],
        "assignments": [assignment_dict(ctx.db, a) for a in assignments],
        "system_identity_id": system.id if system else None,
        "system_email_configured": bool(system
                                        or get_settings().smtp_host),
        "health_summary": health,
        "coverage_by_business": coverage}


_reg("crm_email_connections_status", "admin", "email.accounts.manage",
     "Email connection/identity status + health for businesses you "
     "admin: purpose assignments, coverage, stored health, system "
     "identity - never credentials or usernames. action=dns_check "
     "checks SPF/DKIM/DMARC for an identity; action=test_connection "
     "probes SMTP/SES/IMAP and updates health. Admin-only, default off.",
     {"action": {"type": "string",
                 "enum": ["status", "dns_check", "test_connection"]},
      "connection_id": _s("Connection id (test_connection)."),
      "identity_id": _s("Identity id (dns_check/test_connection)."),
      "selector": _s("DKIM selector (dns_check, optional).")},
     _email_status, _email_preview,
     write_actions=("dns_check", "test_connection"))


# ================================================================ LLM settings
_LLM_GLOBAL_FIELDS = {"default_model", "fallback_model", "task_configs",
                      "budget_alert_percent"}
_LLM_BUSINESS_FIELDS = {"enabled", "monthly_budget_microusd",
                        "auto_classify", "suggested_replies",
                        "model_overrides", "task_configs",
                        "budget_alert_percent", "fallback_model"}


def _llm_plan(ctx, args):
    action = _enum(args, "action", {"get", "update"}, default="get")
    target = _enum(args, "target", {"global", "business"})
    if target is None:
        target = "business" if ctx.business_id else "global"
    business_id = None
    if target == "business":
        business_id = _one_business(ctx)
        _business(ctx, business_id)
    elif not _admin_ids(ctx):
        raise _forbidden("This tool requires owner/admin.")
    plan = {"action": action, "target": target,
            "business_id": business_id}
    if action == "get":
        return plan
    allowed = _LLM_GLOBAL_FIELDS if target == "global" \
        else _LLM_BUSINESS_FIELDS
    provided = {k for k in allowed if k in args}
    wrong = {k for k in (_LLM_GLOBAL_FIELDS | _LLM_BUSINESS_FIELDS)
             - allowed if k in args}
    if wrong:
        raise _bad(f"Fields not valid for {target} LLM settings: "
                   f"{sorted(wrong)}")
    if not provided:
        raise _bad("Provide at least one LLM setting to update")
    changes = {}
    if "default_model" in provided:
        value = args["default_model"]
        if value is not None and (not isinstance(value, str)
                                  or len(value.strip()) > 160):
            raise _bad("default_model must be a string of at most "
                       "160 chars or null")
        changes["default_model"] = (value or "").strip() or None
    if "fallback_model" in provided:
        value = args["fallback_model"]
        if value is not None and (not isinstance(value, str)
                                  or len(value.strip()) > 160):
            raise _bad("fallback_model must be a string of at most "
                       "160 chars or null")
        changes["fallback_model"] = (value or "").strip() or None
    if "task_configs" in provided:
        raw = _obj(args, "task_configs")
        try:
            changes["task_configs"] = ai_service.clean_task_configs(raw)
        except ValueError as exc:
            raise _bad(str(exc))
    if "budget_alert_percent" in provided:
        value = args["budget_alert_percent"]
        if value is not None:
            value = _int(args, "budget_alert_percent", lo=0, hi=100)
        if target == "global" and value is None:
            raise _bad("Global budget_alert_percent cannot be null")
        changes["budget_alert_percent"] = value
    for key in ("enabled", "auto_classify", "suggested_replies"):
        if key in provided:
            changes[key] = _bool(args, key)
    if "monthly_budget_microusd" in provided:
        changes["monthly_budget_microusd"] = _int(
            args, "monthly_budget_microusd", lo=0, required=True)
    if "model_overrides" in provided:
        raw = _obj(args, "model_overrides") or {}
        cleaned = {}
        for task, model in raw.items():
            if task not in ai_service.TASKS:
                raise _bad(f"Unknown AI task: {task}")
            if not isinstance(model, str) or len(model.strip()) > 160:
                raise _bad(f"model_overrides.{task} is invalid")
            if model.strip():
                cleaned[task] = model.strip()
        changes["model_overrides"] = cleaned
    plan["changes"] = changes
    return plan


def _llm_current(ctx, plan):
    if plan["target"] == "global":
        row = ai_service.get_global_settings(ctx.db)
        return {"default_model": row.default_model,
                "fallback_model": row.fallback_model,
                "task_configs": ai_service.parsed_task_configs(row),
                "budget_alert_percent": row.budget_alert_percent}
    row = ai_service.get_ai_settings(ctx.db, plan["business_id"])
    return {"enabled": row.enabled,
            "monthly_budget_microusd": row.monthly_budget_microusd,
            "auto_classify": row.auto_classify,
            "suggested_replies": row.suggested_replies,
            "model_overrides": json.loads(row.model_overrides or "{}"),
            "task_configs": ai_service.parsed_task_configs(row),
            "budget_alert_percent": row.budget_alert_percent,
            "fallback_model": row.fallback_model}


def _llm_preview(ctx, args):
    plan = _llm_plan(ctx, args)
    current = _llm_current(ctx, plan)
    out = {"action": plan["action"], "target": plan["target"],
           "business_id": plan["business_id"],
           "configured": ai_service.is_configured(),
           "current": current,
           "note": "The OpenRouter key is env-only and is never "
                   "returned or settable via MCP."}
    if plan["action"] == "update":
        out["changes"] = plan["changes"]
    return out


def _llm_settings(ctx, args):
    plan = _llm_plan(ctx, args)
    if plan["action"] == "update":
        changes = plan["changes"]
        if plan["target"] == "global":
            row = ai_service.get_global_settings(ctx.db)
            for key, value in changes.items():
                setattr(row, key, json.dumps(value)
                        if key == "task_configs" else value)
            ctx.db.flush()
            _audit(ctx, None, "ai.llm_settings_update",
                   "ai_global_settings", row.id,
                   {"fields": sorted(changes)})
        else:
            row = ai_service.get_ai_settings(ctx.db,
                                             plan["business_id"])
            for key, value in changes.items():
                setattr(row, key, json.dumps(value)
                        if key in ("task_configs", "model_overrides")
                        else value)
            ctx.db.flush()
            _audit(ctx, plan["business_id"], "ai.settings_update",
                   "ai_settings", row.id,
                   {"fields": sorted(changes)})
    from .routers.ai import _global_settings_out, _settings_out
    if plan["target"] == "global":
        out = _global_settings_out(ctx.db)
    else:
        out = _settings_out(ctx.db, plan["business_id"])
    out["target"] = plan["target"]
    if plan["action"] == "update":
        out["updated_fields"] = sorted(plan["changes"])
    return out


_reg("crm_llm_settings", "admin", "ai.view",
     "LLM configuration: action=get returns per-task models, budget "
     "cap/usage and whether OpenRouter is configured (key never "
     "shown); action=update changes global default model/task "
     "configs/budget alert or one business's enabled/budget/task "
     "configs/model overrides. target=global|business. Admin-only, "
     "default off.",
     {"action": {"type": "string", "enum": ["get", "update"]},
      "target": {"type": "string", "enum": ["global", "business"]},
      "default_model": _s("Global default model id (global update; "
                          "null clears)."),
      "fallback_model": _s("Global fallback model id tried after "
                           "primary + per-task fallback on provider/"
                           "429/5xx/timeout/model/invalid-output "
                           "failure, never auth/budget (global update; "
                           "business update = per-business override; "
                           "null clears)."),
      "task_configs": {"type": "object",
                       "description": "Per-task {model, fallback_model, "
                                      "temperature, max_tokens, "
                                      "enabled}."},
      "budget_alert_percent": _i("Budget alert threshold 0-100."),
      "enabled": _b("AI enabled (business update)."),
      "monthly_budget_microusd": _i(
          "Monthly budget cap in micro-USD (business update)."),
      "auto_classify": _b("Auto-classify replies (business)."),
      "suggested_replies": _b("Suggested replies (business)."),
      "model_overrides": {"type": "object",
                          "description": "Legacy per-task model "
                                         "overrides (business)."}},
     _llm_settings, _llm_preview, write_actions=("update",),
     write_scope="ai.manage", idempotent=True)


# ================================================================ API keys
# Public-API scope -> permission the caller must hold to mint it, so
# MCP can never create a credential wider than the caller (MCP.md 6.9).
_PUBLIC_SCOPE_PERMISSION = {
    "contacts:read": "contacts.view", "contacts:write": "contacts.edit",
    "companies:read": "contacts.view",
    "companies:write": "contacts.edit",
    "deals:read": "deals.view", "deals:write": "deals.edit",
    "events:write": "contacts.edit", "finance:read": "finance.view"}


def _key_item(key):
    item = serialize_api_key(key)
    item.pop("last_used_ip", None)
    return item


def _keys_query(ctx, args):
    ids = _admin_ids(ctx)
    if ctx.business_id:
        ids = [b for b in ids if b == ctx.business_id]
    query = ctx.db.query(ApiKey).filter(ApiKey.business_id.in_(ids))
    status = _enum(args, "status", {"active", "revoked", "expired"})
    if status == "revoked":
        query = query.filter(ApiKey.revoked_at.isnot(None))
    elif status == "active":
        query = query.filter(ApiKey.revoked_at.is_(None), or_(
            ApiKey.expires_at.is_(None), ApiKey.expires_at > _now()))
    elif status == "expired":
        query = query.filter(ApiKey.revoked_at.is_(None),
                             ApiKey.expires_at.isnot(None),
                             ApiKey.expires_at <= _now())
    search = _str(args, "search", 200)
    if search:
        like = f"%{search.lower()}%"
        query = query.filter(or_(func.lower(ApiKey.name).like(like),
                                 func.lower(ApiKey.prefix).like(like)))
    return ids, query.order_by(ApiKey.created_at.desc(), ApiKey.id)


def _api_keys_preview(ctx, args):
    ids, query = _keys_query(ctx, args)
    return {"business_ids": ids, "key_count": query.count(),
            "note": "Metadata only (prefix/scopes/expiry/last used); "
                    "key secrets are never returned here."}


def _api_keys_status(ctx, args):
    ids, query = _keys_query(ctx, args)
    out = _page_query(query, args,
                      lambda rows: [_key_item(k) for k in rows])
    out["available_scopes"] = sorted(API_SCOPES)
    out["bundles"] = ["read-only", "sales", "full"]
    return out


_reg("crm_api_keys_status", "admin", "api_keys.manage",
     "API key metadata for businesses you admin: prefix, scopes, "
     "expiry, last used, active/revoked - never the secret or hash. "
     "Admin-only, default off.",
     {**_PAGE, "search": _s("Name/prefix text."),
      "status": {"type": "string",
                 "enum": ["active", "revoked", "expired"]}},
     _api_keys_status, _api_keys_preview)


def _api_key_plan(ctx, args):
    action = _enum(args, "action", {"create", "rotate", "revoke"},
                   required=True)
    business_id = _one_business(ctx)
    business = _business(ctx, business_id)
    role = _actor_role(ctx, business_id)
    if action == "create":
        name = _str(args, "name", 160, required=True)
        scopes = _str_list(args, "scopes", max_items=80)
        if not scopes:
            raise _bad("scopes is required (at least one scope or a "
                       "read-only/sales/full bundle)")
        try:
            expanded = expand_scopes(scopes, role)
            ip_allowlist = validate_ip_allowlist(
                _str_list(args, "ip_allowlist", max_items=50) or [])
        except Exception as exc:  # HTTPException from api_service
            raise _bad(getattr(exc, "detail", str(exc)))
        for scope in expanded:
            if scope == "mcp":
                continue
            if scope.startswith("crm:"):
                permission = scope[4:]
            else:
                permission = _PUBLIC_SCOPE_PERMISSION.get(scope)
            if permission and not has_permission(role, permission):
                raise _forbidden(
                    f"Scope {scope} exceeds your permissions in this "
                    "business; MCP cannot mint wider credentials.")
        rate = _int(args, "rate_limit_per_minute", 300, lo=1,
                    hi=100000)
        expires = _parse_dt(args.get("expires_at"), "expires_at")
        if expires and expires <= _now():
            raise _bad("expires_at must be in the future")
        return {"action": action, "business": business, "name": name,
                "scopes": expanded, "ip_allowlist": ip_allowlist,
                "rate_limit_per_minute": rate, "expires_at": expires}
    key_id = _str(args, "key_id", 64, required=True)
    key = ctx.db.query(ApiKey).filter_by(
        id=key_id, business_id=business_id).first()
    if key is None:
        raise _not_found("API key")
    return {"action": action, "business": business, "key": key}


def _api_key_preview(ctx, args):
    plan = _api_key_plan(ctx, args)
    business = plan["business"]
    if plan["action"] == "create":
        return {"action": "create", "business_id": business.id,
                "business_name": business.name, "name": plan["name"],
                "scopes": plan["scopes"],
                "ip_allowlist": plan["ip_allowlist"],
                "rate_limit_per_minute":
                    plan["rate_limit_per_minute"],
                "expires_at": _iso(plan["expires_at"]),
                "warning": "The full key is shown exactly once in "
                           "the confirmed result and never stored "
                           "or re-shown (idempotent replay returns "
                           "metadata only)."}
    key = plan["key"]
    return {"action": plan["action"], "business_id": business.id,
            "key": _key_item(key),
            "warning": "Rotating revokes the old key immediately and "
                       "shows the new key exactly once."
                       if plan["action"] == "rotate" else
                       "Revoking takes effect immediately."}


def _manage_api_key(ctx, args):
    plan = _api_key_plan(ctx, args)
    business = plan["business"]
    if plan["action"] == "revoke":
        key = plan["key"]
        if not key.revoked_at:
            key.revoked_at = _now()
        ctx.db.flush()
        _audit(ctx, business.id, "api_key.revoke", "api_key", key.id,
               {"prefix": key.prefix})
        return {"ok": True, "key": _key_item(key)}
    full, prefix, key_hash = generate_api_key()
    if plan["action"] == "create":
        key = ApiKey(business_id=business.id, name=plan["name"],
                     prefix=prefix, key_hash=key_hash,
                     scopes=json.dumps(plan["scopes"]),
                     ip_allowlist=json.dumps(plan["ip_allowlist"]),
                     rate_limit_per_minute=
                     plan["rate_limit_per_minute"],
                     expires_at=plan["expires_at"],
                     created_by_user_id=ctx.actor_user_id)
        ctx.db.add(key); ctx.db.flush()
        _audit(ctx, business.id, "api_key.create", "api_key", key.id,
               {"name": key.name, "prefix": prefix,
                "scopes": plan["scopes"]})
        warning = "Copy this key now - it will not be shown again."
    else:
        old = plan["key"]
        key = ApiKey(business_id=business.id, name=old.name,
                     prefix=prefix, key_hash=key_hash, scopes=old.scopes,
                     ip_allowlist=old.ip_allowlist,
                     rate_limit_per_minute=old.rate_limit_per_minute,
                     expires_at=old.expires_at,
                     created_by_user_id=ctx.actor_user_id)
        old.revoked_at = _now()
        ctx.db.add(key); ctx.db.flush()
        _audit(ctx, business.id, "api_key.rotate", "api_key", key.id,
               {"old_prefix": old.prefix, "new_prefix": prefix})
        warning = ("Copy this key now - it will not be shown again. "
                   "The old key is revoked.")
    return {"ok": True, "key": _key_item(key), "api_key": full,
            "secret_shown_once": True, "warning": warning}


_reg("crm_manage_api_key", "admin", "api_keys.manage",
     "Create, rotate or revoke an API key for one business you "
     "admin. Scopes are capped by your role (bundles read-only/"
     "sales/full expand at creation). The full key is shown exactly "
     "once in the confirmed result; previews/audit/replays never "
     "contain it. Admin-only, default off.",
     {"action": {"type": "string",
                 "enum": ["create", "rotate", "revoke"]},
      "key_id": _s("API key id (rotate/revoke)."),
      "name": _s("Key name (create)."),
      "scopes": _arr("Scopes or bundles (create), e.g. "
                     "[\"crm:contacts.view\"] or [\"read-only\"]."),
      "ip_allowlist": _arr("IP/CIDR allowlist (create)."),
      "rate_limit_per_minute": _i("Per-key rate limit (create)."),
      "expires_at": _s("Expiry ISO datetime (create).")},
     _manage_api_key, _api_key_preview, read_write="write",
     sensitive=True, idempotent=True)


# ================================================================ webhooks
def _webhooks_query(ctx, args):
    ids = _admin_ids(ctx)
    if ctx.business_id:
        ids = [b for b in ids if b == ctx.business_id]
    query = (ctx.db.query(WebhookSubscription)
             .filter(WebhookSubscription.business_id.in_(ids),
                     WebhookSubscription.deleted_at.is_(None)))
    search = _str(args, "search", 200)
    if search:
        like = f"%{search.lower()}%"
        query = query.filter(or_(
            func.lower(WebhookSubscription.name).like(like),
            func.lower(WebhookSubscription.url).like(like)))
    return ids, query.order_by(WebhookSubscription.created_at.desc(),
                               WebhookSubscription.id)


def _webhook_item(ctx, sub):
    item = serialize_webhook(sub)
    counts = dict(ctx.db.query(WebhookDelivery.status,
                               func.count(WebhookDelivery.id))
                  .filter_by(subscription_id=sub.id)
                  .group_by(WebhookDelivery.status).all())
    item["deliveries"] = {
        "total": sum(counts.values()),
        "pending": counts.get("pending", 0),
        "succeeded": counts.get("succeeded", 0),
        "failed": counts.get("failed", 0),
        "dead": counts.get("dead", 0)}
    last_failure = (ctx.db.query(WebhookDelivery)
                    .filter(WebhookDelivery.subscription_id == sub.id,
                            WebhookDelivery.status.in_(
                                ("failed", "dead")))
                    .order_by(WebhookDelivery.created_at.desc())
                    .first())
    item["last_failure"] = (
        {"status": last_failure.status,
         "attempts": last_failure.attempts,
         "last_status_code": last_failure.last_status_code,
         "last_error": redact_text(last_failure.last_error or "")
         [:300] or None,
         "created_at": _iso(last_failure.created_at)}
        if last_failure else None)
    return item


def _webhook_plan(ctx, args):
    action = _enum(args, "action",
                   {"list", "create", "update", "delete",
                    "rotate_secret"}, default="list")
    if action == "list":
        ids, query = _webhooks_query(ctx, args)
        return {"action": action, "business_ids": ids, "query": query}
    if action == "create":
        business_id = _one_business(ctx)
        business = _business(ctx, business_id)
        name = _str(args, "name", 160, required=True)
        url = _str(args, "url", 1000, required=True)
        events = _str_list(args, "events", max_items=30)
        if not events:
            raise _bad("events is required (at least one event or *)")
        try:
            url = validate_webhook_url(url)
            events = validate_webhook_events(events)
        except Exception as exc:
            raise _bad(getattr(exc, "detail", str(exc)))
        return {"action": action, "business": business, "name": name,
                "url": url, "events": events,
                "is_active": _bool(args, "is_active", default=True)}
    webhook_id = _str(args, "webhook_id", 64, required=True)
    ids = _admin_ids(ctx)
    if ctx.business_id:
        ids = [b for b in ids if b == ctx.business_id]
    sub = (ctx.db.query(WebhookSubscription)
           .filter(WebhookSubscription.id == webhook_id,
                   WebhookSubscription.business_id.in_(ids),
                   WebhookSubscription.deleted_at.is_(None)).first())
    if sub is None:
        raise _not_found("Webhook")
    plan = {"action": action, "webhook": sub}
    if action == "update":
        changes = {}
        if "name" in args:
            changes["name"] = _str(args, "name", 160, required=True)
        if "url" in args:
            try:
                changes["url"] = validate_webhook_url(
                    _str(args, "url", 1000, required=True))
            except Exception as exc:
                raise _bad(getattr(exc, "detail", str(exc)))
        if "events" in args:
            events = _str_list(args, "events", max_items=30)
            if not events:
                raise _bad("events must not be empty")
            try:
                changes["events"] = validate_webhook_events(events)
            except Exception as exc:
                raise _bad(getattr(exc, "detail", str(exc)))
        if "is_active" in args:
            changes["is_active"] = _bool(args, "is_active")
        if not changes:
            raise _bad("Provide at least one field to update")
        plan["changes"] = changes
    return plan


def _webhooks_preview(ctx, args):
    plan = _webhook_plan(ctx, args)
    if plan["action"] == "list":
        return {"action": "list", "business_ids": plan["business_ids"],
                "webhook_count": plan["query"].count(),
                "note": "Metadata + delivery summary only; signing "
                        "secrets are never returned here."}
    if plan["action"] == "create":
        return {"action": "create",
                "business_id": plan["business"].id,
                "name": plan["name"], "url": plan["url"],
                "events": plan["events"],
                "is_active": plan["is_active"],
                "warning": "The signing secret is shown exactly once "
                           "in the confirmed result."}
    sub = plan["webhook"]
    out = {"action": plan["action"], "webhook": _webhook_item(ctx, sub)}
    if plan["action"] == "update":
        out["changes"] = plan["changes"]
    if plan["action"] == "rotate_secret":
        out["warning"] = ("The new signing secret is shown exactly "
                          "once; receivers must update immediately.")
    return out


def _webhooks_status(ctx, args):
    plan = _webhook_plan(ctx, args)
    if plan["action"] == "list":
        out = _page_query(plan["query"], args,
                          lambda rows: [_webhook_item(ctx, s)
                                        for s in rows])
        out["available_events"] = sorted(WEBHOOK_EVENTS)
        return out
    if plan["action"] == "create":
        business = plan["business"]
        secret, secret_prefix, encrypted = generate_webhook_secret()
        sub = WebhookSubscription(
            business_id=business.id, name=plan["name"], url=plan["url"],
            events=json.dumps(plan["events"]),
            secret_encrypted=encrypted, secret_prefix=secret_prefix,
            is_active=plan["is_active"],
            created_by_user_id=ctx.actor_user_id)
        ctx.db.add(sub); ctx.db.flush()
        _audit(ctx, business.id, "webhook.create", "webhook", sub.id,
               {"name": sub.name, "url": sub.url,
                "events": plan["events"]})
        return {"ok": True, "webhook": _webhook_item(ctx, sub),
                "secret": secret, "secret_shown_once": True,
                "warning": "Copy this secret now - it will not be "
                           "shown again. Verify X-CRM-Signature = "
                           "sha256=HMAC_SHA256(secret, timestamp + "
                           "'.' + body)."}
    sub = plan["webhook"]
    if plan["action"] == "update":
        changes = dict(plan["changes"])
        if "events" in changes:
            changes["events"] = json.dumps(changes["events"])
        for key, value in changes.items():
            setattr(sub, key, value)
        if changes.get("is_active"):
            sub.disabled_at = None
            sub.disabled_reason = None
            sub.consecutive_failures = 0
        ctx.db.flush()
        _audit(ctx, sub.business_id, "webhook.update", "webhook",
               sub.id, {"fields": sorted(plan["changes"])})
        return {"ok": True, "webhook": _webhook_item(ctx, sub)}
    if plan["action"] == "delete":
        item = _webhook_item(ctx, sub)
        sub.deleted_at = _now()
        sub.is_active = False
        ctx.db.flush()
        _audit(ctx, sub.business_id, "webhook.delete", "webhook",
               sub.id)
        return {"ok": True, "deleted": item}
    secret, secret_prefix, encrypted = generate_webhook_secret()
    sub.secret_encrypted = encrypted
    sub.secret_prefix = secret_prefix
    ctx.db.flush()
    _audit(ctx, sub.business_id, "webhook.rotate_secret", "webhook",
           sub.id)
    return {"ok": True, "webhook": _webhook_item(ctx, sub),
            "secret": secret, "secret_shown_once": True,
            "warning": "Copy this secret now - it will not be shown "
                       "again."}


_reg("crm_webhooks_status", "admin", "api_keys.manage",
     "Outgoing webhooks for businesses you admin: action=list shows "
     "metadata + delivery summary/failures (never secrets); "
     "action=create/update/delete/rotate_secret manages one webhook, "
     "with a newly created signing secret shown exactly once. "
     "Admin-only, default off.",
     {**_PAGE, "search": _s("Name/url text."),
      "action": {"type": "string",
                 "enum": ["list", "create", "update", "delete",
                          "rotate_secret"]},
      "webhook_id": _s("Webhook id (update/delete/rotate_secret)."),
      "name": _s("Webhook name (create/update)."),
      "url": _s("Receiver URL, no credentials (create/update)."),
      "events": _arr("Events or [\"*\"] (create/update)."),
      "is_active": _b("Active flag (create/update).")},
     _webhooks_status, _webhooks_preview,
     write_actions=("create", "update", "delete", "rotate_secret"),
     sensitive=True, idempotent=True)


# ================================================================ system
def _scoped_ids(ctx):
    ids = _admin_ids(ctx)
    if ctx.business_id:
        ids = [b for b in ids if b == ctx.business_id]
    return ids


def _status_counts(ctx, model, ids, extra_filter=None):
    query = ctx.db.query(model.status, func.count(model.id)).filter(
        model.business_id.in_(ids))
    if extra_filter is not None:
        query = query.filter(extra_filter)
    return dict(query.group_by(model.status).all())


def _jobs_data(ctx):
    ids = _scoped_ids(ctx)
    now = _now()
    overdue_cutoff = now - timedelta(minutes=5)
    email_jobs = _status_counts(ctx, EmailJob, ids)
    overdue_email = (ctx.db.query(func.count(EmailJob.id)).filter(
        EmailJob.business_id.in_(ids), EmailJob.status == "pending",
        EmailJob.run_at < overdue_cutoff).scalar() or 0) if ids else 0
    recipients = _status_counts(ctx, CampaignRecipient, ids)
    sequences = _status_counts(ctx, SequenceEnrollment, ids)
    sequence_due = (ctx.db.query(func.count(SequenceEnrollment.id))
                    .filter(SequenceEnrollment.business_id.in_(ids),
                            SequenceEnrollment.status == "active",
                            SequenceEnrollment.next_send_at.isnot(None),
                            SequenceEnrollment.next_send_at <= now)
                    .scalar() or 0) if ids else 0
    automations = _status_counts(ctx, AutomationEnrollment, ids)
    automation_runs = _status_counts(ctx, AutomationRun, ids)
    webhook_deliveries = _status_counts(ctx, WebhookDelivery, ids)
    imports = _status_counts(ctx, ImportJob, ids)
    failures = []
    if ids:
        for job in (ctx.db.query(EmailJob)
                    .filter(EmailJob.business_id.in_(ids),
                            EmailJob.status == "failed")
                    .order_by(EmailJob.updated_at.desc()).limit(5)
                    .all()):
            failures.append({
                "queue": "email_jobs", "id": job.id,
                "business_id": job.business_id,
                "job_type": job.job_type, "attempts": job.attempts,
                "last_error": redact_text(job.last_error or "")[:300]
                or None, "updated_at": _iso(job.updated_at)})
        for delivery in (ctx.db.query(WebhookDelivery)
                         .filter(WebhookDelivery.business_id.in_(ids),
                                 WebhookDelivery.status.in_(
                                     ("failed", "dead")))
                         .order_by(WebhookDelivery.created_at.desc())
                         .limit(5).all()):
            failures.append({
                "queue": "webhook_deliveries", "id": delivery.id,
                "business_id": delivery.business_id,
                "event_type": delivery.event_type,
                "status": delivery.status,
                "attempts": delivery.attempts,
                "last_error": redact_text(delivery.last_error or "")
                [:300] or None,
                "created_at": _iso(delivery.created_at)})
    return {
        "business_ids": ids,
        # No worker heartbeat table exists; never invent liveness.
        "worker_status": "unknown_no_heartbeat",
        "worker_note": "Queue depths are exact DB counts. There is "
                       "no worker heartbeat record, so liveness is "
                       "inferred only from overdue pending work.",
        "queues": {
            "email_jobs": email_jobs,
            "campaign_recipients": recipients,
            "sequence_enrollments": sequences,
            "automation_enrollments": automations,
            "automation_runs": automation_runs,
            "webhook_deliveries": webhook_deliveries,
            "import_jobs": imports},
        "due_now": {"email_jobs_overdue_pending": overdue_email,
                    "sequence_steps_due": sequence_due},
        "recent_failures": failures}


def _jobs_preview(ctx, args):
    data = _jobs_data(ctx)
    return {"business_ids": data["business_ids"],
            "queues": data["queues"], "due_now": data["due_now"]}


def _jobs_status(ctx, args):
    return _jobs_data(ctx)


_reg("crm_jobs_status", "system", "audit.view",
     "Worker queue depths for businesses you admin: email jobs, "
     "campaign recipients, sequence/automation enrollments + runs, "
     "webhook deliveries, imports, overdue pending work and recent "
     "failures (errors redacted, no payloads). Worker liveness is "
     "honestly unknown (no heartbeat). Admin-only, default off.",
     {}, _jobs_status, _jobs_preview)


def _audit_query(ctx, args):
    ids = _scoped_ids(ctx)
    query = ctx.db.query(AuditLog).filter(or_(
        AuditLog.business_id.in_(ids), AuditLog.business_id.is_(None)))
    action = _str(args, "action", 100)
    if action:
        query = query.filter(AuditLog.action == action)
    entity_type = _str(args, "entity_type", 50)
    if entity_type:
        query = query.filter(AuditLog.entity_type == entity_type)
    actor = _str(args, "actor_user_id", 64)
    if actor:
        query = query.filter(AuditLog.actor_user_id == actor)
    date_from = _parse_dt(args.get("date_from"), "date_from")
    date_to = _parse_dt(args.get("date_to"), "date_to")
    if date_from:
        query = query.filter(AuditLog.created_at >= date_from)
    if date_to:
        query = query.filter(AuditLog.created_at <= date_to)
    search = _str(args, "search", 200)
    if search:
        like = f"%{search.lower()}%"
        query = query.filter(or_(
            func.lower(AuditLog.action).like(like),
            func.lower(AuditLog.entity_type).like(like),
            func.lower(AuditLog.details).like(like)))
    return ids, query.order_by(AuditLog.created_at.desc(), AuditLog.id)


def _audit_preview(ctx, args):
    ids, query = _audit_query(ctx, args)
    return {"business_ids": ids, "matching_count": query.count(),
            "note": "Includes MCP/chatbot tool calls. Details are "
                    "redacted; secrets are never stored in audit."}


def _audit_log(ctx, args):
    from .mcp_service import redact_args
    ids, query = _audit_query(ctx, args)

    def serialize(rows):
        actor_ids = {r.actor_user_id for r in rows if r.actor_user_id}
        actors = {u.id: u.name for u in ctx.db.query(User).filter(
            User.id.in_(actor_ids)).all()} if actor_ids else {}
        items = []
        for row in rows:
            try:
                details = json.loads(row.details or "null")
            except ValueError:
                details = row.details
            items.append({
                "id": row.id, "business_id": row.business_id,
                "actor_user_id": row.actor_user_id,
                "actor_name": actors.get(row.actor_user_id),
                "action": row.action, "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "details": redact_args(details),
                "created_at": _iso(row.created_at)})
        return items

    return _page_query(query, args, serialize)


_reg("crm_audit_log", "system", "audit.view",
     "Search the audit log (who did what) for businesses you admin "
     "plus global rows, including MCP/chatbot calls themselves. "
     "Filter by action/entity/actor/date/search; details redacted. "
     "Admin-only, default off.",
     {**_PAGE, "search": _s("Action/entity/details text."),
      "action": _s("Exact action, e.g. mcp_external.tool_call."),
      "entity_type": _s("Exact entity type."),
      "actor_user_id": _s("Actor user id."),
      "date_from": _s("From ISO datetime."),
      "date_to": _s("To ISO datetime.")},
     _audit_log, _audit_preview)


def _admin_logs_query(ctx, args):
    from .routers.admin_logs import _filtered_query, _parse_date
    from fastapi import HTTPException
    ids = _scoped_ids(ctx)
    level = _enum(args, "level", {"error", "warning", "critical"})
    source = _enum(args, "source",
                   {"api", "worker", "email", "imap", "automation",
                    "ai", "system"})
    try:
        date_from = _parse_date(_str(args, "date_from", 64),
                                end_of_day=False)
        date_to = _parse_date(_str(args, "date_to", 64),
                              end_of_day=True)
    except HTTPException as exc:
        raise _bad(str(exc.detail))
    query = _filtered_query(
        ctx.db, level=level, source=source, business_id=None,
        date_from=date_from, date_to=date_to,
        search=_str(args, "search", 200),
        include_warnings=_bool(args, "include_warnings", default=True))
    # MCP scoping is stricter than REST: only businesses the caller
    # admins, plus global (business-less) rows.
    query = query.filter(or_(SystemLog.business_id.in_(ids),
                             SystemLog.business_id.is_(None)))
    return ids, query


def _admin_log_item(ctx, row, detail=False):
    from .routers.admin_logs import _item, _names
    users, businesses = _names(ctx.db, [row])
    item = _item(row, users, businesses)
    item["message"] = redact_text(item["message"])
    if detail:
        item["stack_trace"] = redact_text(row.stack_trace or "") \
            or None
        item["context"] = redact_context(row.context or {})
        item["fingerprint"] = row.fingerprint
    return item


def _admin_logs_preview(ctx, args):
    log_id = _str(args, "log_id", 64)
    if log_id:
        ids = _scoped_ids(ctx)
        row = ctx.db.query(SystemLog).filter(
            SystemLog.id == log_id,
            or_(SystemLog.business_id.in_(ids),
                SystemLog.business_id.is_(None))).first()
        if row is None:
            raise _not_found("Log")
        return {"log_id": log_id, "level": row.level,
                "source": row.source,
                "occurrence_count": row.occurrence_count}
    ids, query = _admin_logs_query(ctx, args)
    return {"business_ids": ids, "matching_count": query.count()}


def _admin_logs(ctx, args):
    log_id = _str(args, "log_id", 64)
    if log_id:
        ids = _scoped_ids(ctx)
        row = ctx.db.query(SystemLog).filter(
            SystemLog.id == log_id,
            or_(SystemLog.business_id.in_(ids),
                SystemLog.business_id.is_(None))).first()
        if row is None:
            raise _not_found("Log")
        return {"log": _admin_log_item(ctx, row, detail=True)}
    ids, query = _admin_logs_query(ctx, args)
    counts = dict(query.with_entities(
        SystemLog.level, func.count(SystemLog.id))
        .group_by(SystemLog.level).all())
    ordered = query.order_by(SystemLog.last_seen_at.desc(),
                             SystemLog.created_at.desc())
    out = _page_query(ordered, args,
                      lambda rows: [_admin_log_item(ctx, r)
                                    for r in rows])
    out["counts"] = {"error": counts.get("error", 0),
                     "warning": counts.get("warning", 0),
                     "critical": counts.get("critical", 0)}
    out["counts"]["total"] = sum(out["counts"].values())
    settings_row = ctx.db.get(SystemLogSettings, 1)
    out["settings"] = (
        {"capture_warnings": bool(settings_row.capture_warnings),
         "retention_days": int(settings_row.retention_days),
         "max_rows": int(settings_row.max_rows)}
        if settings_row else
        {"capture_warnings": True, "retention_days": 90,
         "max_rows": 10000})
    return out


_reg("crm_admin_logs", "system", "audit.view",
     "Search admin system logs (deduped diagnostics) for businesses "
     "you admin plus global rows: level/source/date/search filters, "
     "counts, log settings; log_id returns redacted stack/context. "
     "Admin-only, default off.",
     {**_PAGE, "search": _s("Message/exception/path text."),
      "level": {"type": "string",
                "enum": ["error", "warning", "critical"]},
      "source": {"type": "string",
                 "enum": ["api", "worker", "email", "imap",
                          "automation", "ai", "system"]},
      "include_warnings": _b("Include warnings (default true)."),
      "date_from": _s("From date/datetime (last_seen_at)."),
      "date_to": _s("To date/datetime (last_seen_at)."),
      "log_id": _s("Single log id for detail.")},
     _admin_logs, _admin_logs_preview)


def _clear_logs_plan(ctx, args):
    log_id = _str(args, "log_id", 64)
    if log_id:
        ids = _scoped_ids(ctx)
        query = ctx.db.query(SystemLog).filter(
            SystemLog.id == log_id,
            or_(SystemLog.business_id.in_(ids),
                SystemLog.business_id.is_(None)))
        if query.count() == 0:
            raise _not_found("Log")
        return {"ids": ids, "query": query, "log_id": log_id}
    ids, query = _admin_logs_query(ctx, args)
    return {"ids": ids, "query": query, "log_id": None}


def _clear_logs_preview(ctx, args):
    plan = _clear_logs_plan(ctx, args)
    counts = dict(plan["query"].with_entities(
        SystemLog.level, func.count(SystemLog.id))
        .group_by(SystemLog.level).all())
    return {"business_ids": plan["ids"], "log_id": plan["log_id"],
            "would_delete": sum(counts.values()),
            "by_level": counts,
            "warning": "Deletion is permanent; audit rows are not "
                       "affected."}


def _clear_admin_logs(ctx, args):
    plan = _clear_logs_plan(ctx, args)
    deleted = plan["query"].delete(synchronize_session=False)
    ctx.db.flush()
    _audit(ctx, None, "admin_logs.deleted", "system_log",
           plan["log_id"],
           {"deleted": deleted, "business_ids": plan["ids"],
            "filtered": bool(plan["log_id"] or args.get("level")
                             or args.get("source")
                             or args.get("search"))})
    return {"ok": True, "deleted": deleted}


_reg("crm_clear_admin_logs", "system", "audit.view",
     "Delete admin system logs matching level/source/date/search "
     "filters (or one log_id), scoped to businesses you admin plus "
     "global rows. Preview shows the exact count. Admin-only, "
     "default off.",
     {"log_id": _s("Single log id to delete."),
      "level": {"type": "string",
                "enum": ["error", "warning", "critical"]},
      "source": {"type": "string",
                 "enum": ["api", "worker", "email", "imap",
                          "automation", "ai", "system"]},
      "include_warnings": _b("Include warnings (default true)."),
      "date_from": _s("From date/datetime (last_seen_at)."),
      "date_to": _s("To date/datetime (last_seen_at)."),
      "search": _s("Message/exception/path text.")},
     _clear_admin_logs, _clear_logs_preview, read_write="write",
     idempotent=True)


# ================================================================ MCP meta
def _mcp_target_business(ctx, args):
    target = _str(args, "target_business_id", 64)
    if target is None:
        return None
    if target not in _admin_ids(ctx):
        raise _forbidden("You do not admin that business.")
    return target


def _mcp_settings_payload(ctx, args):
    from .mcp_service import (channel_enabled, effective_tier,
                              get_business_settings, get_mcp_settings,
                              tool_enabled)
    settings = get_mcp_settings(ctx.db)
    target = _mcp_target_business(ctx, args)
    businesses = []
    for bid in _admin_ids(ctx):
        business = ctx.db.get(Business, bid)
        row = get_business_settings(ctx.db, bid)
        businesses.append({
            "business_id": bid,
            "business_name": business.name if business else None,
            "role": ctx.roles.get(bid),
            "external_enabled": row.external_enabled if row else None,
            "chatbot_enabled": row.chatbot_enabled if row else None,
            "effective_external_enabled": channel_enabled(
                ctx.db, "mcp_external", bid, settings),
            "effective_chatbot_enabled": channel_enabled(
                ctx.db, "chatbot", bid, settings)})
    group_filter = _enum(args, "group", set(GROUP_LABELS))
    search = (_str(args, "search", 120) or "").lower()
    tools = []
    for tool in all_tools():
        if group_filter and tool.group != group_filter:
            continue
        if search and search not in tool.name:
            continue
        tools.append({
            "name": tool.name, "group": tool.group,
            "read_write": tool.read_write, "scope": tool.scope,
            "write_actions": list(tool.write_actions),
            "write_scope": tool.write_scope,
            "default_enabled": tool.default_enabled,
            "default_approval_tier": tool.approval_tier,
            "tier_floor": tool.tier_floor,
            "write_tier_floor": tool.write_tier_floor,
            "effective_enabled": tool_enabled(ctx.db, tool, target),
            "effective_approval_tier": effective_tier(
                ctx.db, tool, target)})
    from . import mcp_resources
    resources = [{
        "name": d.slug, "toggle_name": d.name, "group": d.group,
        "scope": d.scope, "uri_template": d.uri_template,
        "default_enabled": d.default_enabled,
        "effective_enabled": mcp_resources._enabled(ctx.db, d, target)}
        for d in mcp_resources.all_resources()
        if not group_filter or d.group == group_filter]
    prompts = [{
        "name": d.name, "toggle_name": d.toggle_name,
        "group": d.group, "scope": d.scope,
        "default_enabled": d.default_enabled,
        "effective_enabled": mcp_resources._enabled(ctx.db, d, target)}
        for d in mcp_resources.all_prompts()
        if not group_filter or d.group == group_filter]
    return {"enabled": settings.enabled,
            "external_enabled": settings.external_enabled,
            "chatbot_enabled": settings.chatbot_enabled,
            "target_business_id": target,
            "businesses": businesses,
            "groups": [{"group": name, "label": label}
                       for name, label in GROUP_LABELS.items()],
            "tools": tools, "tool_count": len(tools),
            "resources": resources, "prompts": prompts}


def _mcp_plan(ctx, args):
    action = _enum(args, "action",
                   {"get", "set_master", "set_channel", "set_tool",
                    "set_group"}, default="get")
    if not _admin_ids(ctx):
        raise _forbidden("This tool requires owner/admin.")
    plan = {"action": action}
    if action == "get":
        _mcp_target_business(ctx, args)  # validate
        return plan
    if action == "set_master":
        if "enabled" not in args or not isinstance(args["enabled"],
                                                   bool):
            raise _bad("enabled (boolean) is required")
        plan["enabled"] = args["enabled"]
        return plan
    if action == "set_channel":
        plan["channel"] = _enum(args, "channel",
                                {"external", "chatbot"}, required=True)
        plan["target_business_id"] = _mcp_target_business(ctx, args)
        if "enabled" not in args:
            raise _bad("enabled is required (boolean, or null to "
                       "clear a per-business override)")
        enabled = args["enabled"]
        if enabled is not None and not isinstance(enabled, bool):
            raise _bad("enabled must be a boolean or null")
        if enabled is None and not plan["target_business_id"]:
            raise _bad("Global channel switches cannot be null; "
                       "null only clears a per-business override")
        plan["enabled"] = enabled
        return plan
    # set_tool / set_group
    plan["target_business_id"] = _mcp_target_business(ctx, args)
    if "enabled" not in args and "approval_tier" not in args:
        raise _bad("Provide enabled and/or approval_tier "
                   "(null clears to inherit)")
    if "enabled" in args:
        enabled = args["enabled"]
        if enabled is not None and not isinstance(enabled, bool):
            raise _bad("enabled must be a boolean or null")
        plan["enabled"] = enabled
    if "approval_tier" in args:
        tier = args["approval_tier"]
        if tier is not None and tier not in TIER_RANK:
            raise _bad("approval_tier must be auto, confirm, "
                       "admin-only or null")
        plan["approval_tier"] = tier
    if action == "set_tool":
        tool_name = _str(args, "tool_name", 120, required=True)
        tool = get_tool(tool_name)
        if tool is None:
            # P7: resource:<slug> / prompt:<name> toggle keys.
            from . import mcp_resources
            extra = mcp_resources.get_toggle_definition(tool_name)
            if extra is not None:
                tool = mcp_resources.toggle_view(extra)
        if tool is None:
            raise _not_found("Tool")
        plan["tool"] = tool
        tier = plan.get("approval_tier")
        if tier is not None:
            floors = [tool.tier_floor]
            if tool.write_tier_floor:
                floors.append(tool.write_tier_floor)
            floor = max(floors, key=lambda t: TIER_RANK[t])
            if TIER_RANK[tier] < TIER_RANK[floor]:
                raise _bad(
                    f"{tool.name} cannot go below its tier floor "
                    f"'{floor}'", details={"tier_floor": floor})
    else:
        group = _enum(args, "group", set(GROUP_LABELS), required=True)
        plan["group"] = group
        tier = plan.get("approval_tier")
        if tier is not None:
            floors = [max([t.tier_floor, t.write_tier_floor or "auto"],
                          key=lambda x: TIER_RANK[x])
                      for t in all_tools() if t.group == group]
            floor = max(floors, key=lambda t: TIER_RANK[t]) \
                if floors else "auto"
            if TIER_RANK[tier] < TIER_RANK[floor]:
                raise _bad(
                    f"Group {group} cannot go below '{floor}' (the "
                    "highest tier floor of its tools); set tiers "
                    "per tool instead",
                    details={"tier_floor": floor})
    return plan


def _mcp_preview(ctx, args):
    from .mcp_service import (effective_tier, get_business_settings,
                              get_mcp_settings, tool_enabled)
    plan = _mcp_plan(ctx, args)
    settings = get_mcp_settings(ctx.db)
    action = plan["action"]
    if action == "get":
        payload = _mcp_settings_payload(ctx, args)
        return {"action": "get", "enabled": payload["enabled"],
                "external_enabled": payload["external_enabled"],
                "chatbot_enabled": payload["chatbot_enabled"],
                "tool_count": payload["tool_count"],
                "enabled_tool_count": sum(
                    1 for t in payload["tools"]
                    if t["effective_enabled"])}
    warnings = []
    if action == "set_master":
        if not plan["enabled"]:
            warnings.append("Disabling the master switch hides and "
                            "rejects every MCP/chatbot tool "
                            "immediately (Settings UI can re-enable).")
        return {"action": action,
                "current": {"enabled": settings.enabled},
                "proposed": {"enabled": plan["enabled"]},
                "warnings": warnings}
    if action == "set_channel":
        target = plan["target_business_id"]
        field = f"{plan['channel']}_enabled"
        if target:
            row = get_business_settings(ctx.db, target)
            current = getattr(row, field) if row else None
        else:
            current = getattr(settings, field)
        return {"action": action, "channel": plan["channel"],
                "target_business_id": target,
                "current": {field: current},
                "proposed": {field: plan["enabled"]},
                "warnings": warnings}
    target = plan["target_business_id"]
    proposed = {k: plan[k] for k in ("enabled", "approval_tier")
                if k in plan}
    if action == "set_tool":
        tool = plan["tool"]
        if proposed.get("enabled") is False \
                and tool.name == "crm_mcp_settings":
            warnings.append("Disabling crm_mcp_settings itself: "
                            "re-enable it in Settings -> MCP.")
        if proposed.get("enabled") is True \
                and tool.group in ("admin", "system"):
            warnings.append("Enabling an admin/system tool: it stays "
                            "admin-only (owner/admin JWT, never API "
                            "keys) but becomes callable.")
        return {"action": action, "tool_name": tool.name,
                "group": tool.group,
                "target_business_id": target,
                "current": {
                    "effective_enabled": tool_enabled(
                        ctx.db, tool, target),
                    "effective_approval_tier": effective_tier(
                        ctx.db, tool, target),
                    "default_enabled": tool.default_enabled,
                    "tier_floor": tool.tier_floor},
                "proposed": proposed, "warnings": warnings}
    group_tools = [t for t in all_tools()
                   if t.group == plan["group"]]
    if proposed.get("enabled") is True \
            and plan["group"] in ("admin", "system"):
        warnings.append("Enabling an admin/system group alone does "
                        "not expose its default-off tools; each tool "
                        "still needs an explicit tool-level enable.")
    return {"action": action, "group": plan["group"],
            "target_business_id": target,
            "tool_count": len(group_tools),
            "currently_enabled_count": sum(
                1 for t in group_tools
                if tool_enabled(ctx.db, t, target)),
            "proposed": proposed, "warnings": warnings}


def _mcp_settings(ctx, args):
    from .mcp_service import (effective_tier, get_business_settings,
                              get_mcp_settings, tool_enabled,
                              upsert_tool_setting)
    from .models import McpBusinessSettings
    plan = _mcp_plan(ctx, args)
    action = plan["action"]
    if action == "get":
        return _mcp_settings_payload(ctx, args)
    settings = get_mcp_settings(ctx.db)
    if action == "set_master":
        old = settings.enabled
        settings.enabled = plan["enabled"]
        ctx.db.flush()
        _audit(ctx, None, "mcp.settings_changed", "mcp_settings",
               settings.id,
               {"changes": {"enabled": {"old": old,
                                        "new": plan["enabled"]}}})
        return {"ok": True, "enabled": settings.enabled,
                "external_enabled": settings.external_enabled,
                "chatbot_enabled": settings.chatbot_enabled}
    if action == "set_channel":
        field = f"{plan['channel']}_enabled"
        target = plan["target_business_id"]
        if target:
            row = get_business_settings(ctx.db, target)
            if row is None:
                row = McpBusinessSettings(business_id=target)
                ctx.db.add(row); ctx.db.flush()
            old = getattr(row, field)
            setattr(row, field, plan["enabled"])
            entity_id = row.id
        else:
            old = getattr(settings, field)
            setattr(settings, field, plan["enabled"])
            entity_id = settings.id
        ctx.db.flush()
        _audit(ctx, target, "mcp.settings_changed", "mcp_settings",
               entity_id,
               {"changes": {field: {"old": old,
                                    "new": plan["enabled"]}},
                "business_id": target})
        return {"ok": True, "channel": plan["channel"],
                "target_business_id": target, field: plan["enabled"]}
    target = plan["target_business_id"]
    enabled = plan["enabled"] if "enabled" in plan else ...
    tier = plan["approval_tier"] if "approval_tier" in plan else ...
    if action == "set_tool":
        tool = plan["tool"]
        row, old = upsert_tool_setting(
            ctx.db, tool_name=tool.name, business_id=target,
            enabled=enabled, approval_tier=tier)
        _audit(ctx, target, "mcp.tool_setting_changed",
               "mcp_tool_setting", row.id,
               {"tool_name": tool.name, "business_id": target,
                "old": old,
                "new": {"enabled": row.enabled,
                        "approval_tier": row.approval_tier}})
        return {"ok": True, "tool_name": tool.name,
                "target_business_id": target,
                "setting": {"enabled": row.enabled,
                            "approval_tier": row.approval_tier},
                "effective_enabled": tool_enabled(ctx.db, tool,
                                                  target),
                "effective_approval_tier": effective_tier(
                    ctx.db, tool, target)}
    row, old = upsert_tool_setting(
        ctx.db, group_name=plan["group"], business_id=target,
        enabled=enabled, approval_tier=tier)
    _audit(ctx, target, "mcp.tool_setting_changed",
           "mcp_tool_setting", row.id,
           {"group": plan["group"], "business_id": target, "old": old,
            "new": {"enabled": row.enabled,
                    "approval_tier": row.approval_tier}})
    return {"ok": True, "group": plan["group"],
            "target_business_id": target,
            "setting": {"enabled": row.enabled,
                        "approval_tier": row.approval_tier}}


_reg("crm_mcp_settings", "admin", "settings.edit",
     "MCP control plane (meta): action=get shows master/channel "
     "switches, your businesses and every tool's effective enabled/"
     "tier/floor; set_master/set_channel/set_tool/set_group toggle "
     "them (enabled/approval_tier null clears to inherit; "
     "target_business_id for per-business overrides you admin). "
     "Tier floors are enforced. Admin-only, default off.",
     {"action": {"type": "string",
                 "enum": ["get", "set_master", "set_channel",
                          "set_tool", "set_group"]},
      "target_business_id": _s("Business for a per-business "
                               "override/channel (must admin it)."),
      "channel": {"type": "string", "enum": ["external", "chatbot"]},
      "tool_name": _s("Tool name (set_tool)."),
      "group": _s("Tool group (set_group, or get filter)."),
      "search": _s("Tool name filter (get)."),
      "enabled": {"type": ["boolean", "null"],
                  "description": "Enable/disable; null clears to "
                                 "inherit (tool/group/business "
                                 "channel)."},
      "approval_tier": {"type": ["string", "null"],
                        "enum": ["auto", "confirm", "admin-only",
                                 None],
                        "description": "Tier setting; null clears "
                                       "to inherit. Never below "
                                       "the floor."}},
     _mcp_settings, _mcp_preview,
     write_actions=("set_master", "set_channel", "set_tool",
                    "set_group"),
     idempotent=True)
