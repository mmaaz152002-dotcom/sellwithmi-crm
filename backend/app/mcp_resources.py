"""MCP P7: resources + prompts (docs/MCP.md sections 4-5).

Resources are read-only, scope- + permission- + toggle-filtered exactly
like tools: a disabled group/resource is unlisted and a direct read is
rejected ``tool_disabled``; business isolation is identical (API keys
only ever see their bound business, cross-business URIs are
``not_found`` - no existence leak). Prompts are server-provided
templates that expand to tool-call instructions under the caller's own
scopes/tiers; they grant nothing and never bypass confirm tiers
(campaign_plan stops before launch, build_automation asks before
publish).

Registry/toggle/usage: every resource/prompt registers metadata here
(name/group/scope/default_enabled). The toggle key stored in
``mcp_tool_settings.tool_name`` is ``resource:<slug>`` /
``prompt:<name>`` so Settings -> MCP toggles (global + per-business)
and the usage log cover them with no schema change; usage rows carry
that prefixed name so resource/prompt calls are distinguishable from
tool calls. Reads/gets are audited + usage-logged like tool calls and
share the read rate-limit budget.
"""
import json, re, time
from dataclasses import dataclass, field
from typing import Callable

from . import mcp_service
from .mcp_registry import GROUP_LABELS, ToolError
from .models import (Business, BusinessBrandKit, BusinessEmailFooter,
                     CustomField, EmailIdentity, EmailIdentityAssignment,
                     EmailTemplate, ExitReason, Expense, FinanceCategory,
                     Payment, Pipeline, Product)
from .permissions import PERMISSIONS, has_permission

MAX_ITEMS = 200  # resource list cap; total + truncated flag reported


@dataclass
class ResourceDef:
    slug: str  # schema | pipelines | ... | me-permissions
    group: str  # catalog group whose toggle also gates this resource
    scope: str | None  # CRM permission; None = own credential only
    description: str
    uri_template: str
    builder: Callable  # (db, caller, business_id|None) -> dict
    default_enabled: bool = True
    business_scoped: bool = True
    # me/permissions must stay reachable for troubleshooting even when a
    # domain group is off; master/channel + its own toggle still apply.
    group_toggle_exempt: bool = False

    # Duck-typed ToolDef surface so mcp_service toggle/scope/permission
    # resolution is reused verbatim (one auth path, no second ruleset).
    write_actions: tuple = ()
    read_write: str = "read"
    approval_tier: str = "auto"
    tier_floor: str = "auto"
    rate_limit_per_minute: int | None = None

    @property
    def name(self) -> str:  # toggle/usage key
        return f"resource:{self.slug}"

    @property
    def required_permissions(self) -> tuple:
        return (self.scope,) if self.scope else ()

    def required_permissions_for(self, args=None) -> tuple:
        return self.required_permissions

    def tier_for(self, args=None) -> str:
        return "auto"

    def tier_floor_for(self, args=None) -> str:
        return "auto"

    def is_write_mode(self, args=None) -> bool:
        return False

    def rate_class_for(self, args=None) -> str:
        return "read"


@dataclass
class PromptDef:
    name: str  # weekly_report | build_automation | ...
    group: str
    scope: str
    description: str
    arguments: list  # [{name, description, required}]
    tools: tuple  # tool names the expansion instructs the client to use
    builder: Callable  # (args, business_id|None, unavailable_tools) -> str
    default_enabled: bool = True
    write_actions: tuple = ()
    read_write: str = "read"
    approval_tier: str = "auto"
    tier_floor: str = "auto"
    rate_limit_per_minute: int | None = None

    @property
    def toggle_name(self) -> str:
        return f"prompt:{self.name}"

    @property
    def required_permissions(self) -> tuple:
        return (self.scope,)

    def required_permissions_for(self, args=None) -> tuple:
        return self.required_permissions

    def tier_for(self, args=None) -> str:
        return "auto"

    def tier_floor_for(self, args=None) -> str:
        return "auto"

    def is_write_mode(self, args=None) -> bool:
        return False

    def rate_class_for(self, args=None) -> str:
        return "read"


class _ToggleView:
    """Adapter so tool_enabled()/effective_tier() resolve a prompt by
    its toggle key while PromptDef.name stays the public prompt name.
    Also used by crm_mcp_settings set_tool for resource:/prompt: keys."""

    def __init__(self, definition):
        self.name = definition.toggle_name \
            if isinstance(definition, PromptDef) else definition.name
        self.group = definition.group
        self.default_enabled = definition.default_enabled
        self.tier_floor = "auto"
        self.write_tier_floor = None
        self.approval_tier = "auto"
        self.write_actions = ()

    def tier_for(self, args=None):
        return "auto"

    def tier_floor_for(self, args=None):
        return "auto"


def toggle_view(definition):
    return _ToggleView(definition)


def _enabled(db, definition, business_id) -> bool:
    view = _ToggleView(definition) if isinstance(definition, PromptDef) \
        else definition
    if getattr(definition, "group_toggle_exempt", False):
        # Own toggle rows only (global, then per-business); group rows
        # do not gate this resource.
        from .models import McpToolSetting
        rows = db.query(McpToolSetting).filter_by(
            tool_name=view.name).all()
        by_scope = {("business" if r.business_id else "global"): r
                    for r in rows
                    if not r.business_id or r.business_id == business_id}
        for key in ("business", "global"):
            row = by_scope.get(key)
            if row is not None and row.enabled is not None:
                return bool(row.enabled)
        return bool(definition.default_enabled)
    return mcp_service.tool_enabled(db, view, business_id)


def _authorized(db, caller, definition, target=None) -> list:
    """Businesses where channel + toggle + scope + permission pass."""
    if target:
        candidates = [target]
    elif caller.business_id:
        candidates = [caller.business_id]
    else:
        candidates = list(caller.roles.keys())
    if definition.scope and not mcp_service._scope_ok(caller, definition):
        return []
    settings = mcp_service.get_mcp_settings(db)
    return [bid for bid in candidates
            if (not definition.scope
                or mcp_service._permission_ok(caller, definition, bid))
            and mcp_service.channel_enabled(db, caller.source, bid,
                                            settings)
            and _enabled(db, definition, bid)]


def _reject_reason(db, caller, definition, business_id) -> ToolError:
    """Why an authorized-check failed, without leaking other businesses."""
    label = definition.name if isinstance(definition, ResourceDef) \
        else definition.toggle_name
    if definition.scope and not mcp_service._scope_ok(caller, definition):
        return ToolError(
            "forbidden_scope",
            f"Credential is missing scope crm:{definition.scope} "
            f"for {label}.", status=403)
    if definition.scope and business_id \
            and not mcp_service._permission_ok(caller, definition,
                                               business_id):
        return ToolError(
            "forbidden_permission",
            f"Missing permission {definition.scope} for {label}.",
            status=403)
    return ToolError(
        "tool_disabled",
        f"{label} is disabled by an administrator in Settings → MCP.",
        status=403)


def _log(db, caller, definition, business_id, success, error_code,
         started, args, request_id=None):
    name = definition.name if isinstance(definition, ResourceDef) \
        else definition.toggle_name
    mcp_service._log_call(
        db, caller, name, definition.group, business_id, success,
        error_code, "auto", int((time.monotonic() - started) * 1000),
        args, request_id)


# ------------------------------------------------------------- builders
def _capped(items, total=None):
    total = len(items) if total is None else total
    return {"items": items[:MAX_ITEMS], "total": total,
            "truncated": total > MAX_ITEMS}


def _json_list(raw):
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except (ValueError, TypeError):
        return []


def _build_schema(db, caller, business_id):
    from .contact_import import LIFECYCLES
    business = db.get(Business, business_id)
    fields = (db.query(CustomField)
              .filter_by(business_id=business_id)
              .order_by(CustomField.sort_order, CustomField.label,
                        CustomField.id).all())
    currencies = {business.currency}
    currencies |= {row[0] for row in db.query(Product.currency)
                   .filter(Product.business_id == business_id,
                           Product.deleted_at.is_(None)).distinct().all()
                   if row[0]}
    return {
        "business": {"id": business.id, "name": business.name,
                     "slug": business.slug, "color": business.color,
                     "currency": business.currency,
                     "timezone": business.timezone,
                     "status": business.status,
                     "role": caller.roles.get(business_id)},
        "custom_fields": _capped([{
            "id": f.id, "key": f.key, "label": f.label,
            "field_type": f.field_type, "options": _json_list(f.options),
            "required": f.required, "sort_order": f.sort_order}
            for f in fields]),
        "lifecycle_stages": sorted(LIFECYCLES),
        "currencies": sorted(currencies),
        "timezone": business.timezone,
        "money": "integer minor units + currency; never floats",
    }


def _build_pipelines(db, caller, business_id):
    from .routers.deals import serialize_pipeline
    rows = (db.query(Pipeline)
            .filter(Pipeline.business_id == business_id,
                    Pipeline.deleted_at.is_(None))
            .order_by(Pipeline.sort_order, Pipeline.created_at,
                      Pipeline.id).all())
    reasons = (db.query(ExitReason)
               .filter_by(business_id=business_id, is_active=True)
               .order_by(ExitReason.sort_order, ExitReason.name).all())
    return {"business_id": business_id,
            "pipelines": _capped([serialize_pipeline(db, p)
                                  for p in rows]),
            "exit_reasons": _capped([{
                "id": r.id, "name": r.name, "category": r.category,
                "sort_order": r.sort_order} for r in reasons])}


def _build_products(db, caller, business_id):
    from .routers.deals import serialize_product
    rows = (db.query(Product)
            .filter(Product.business_id == business_id,
                    Product.deleted_at.is_(None))
            .order_by(Product.sort_order, Product.name, Product.id).all())
    items = []
    for product in rows:
        item = serialize_product(product)
        item.pop("external_price_id", None)  # external id, not needed
        items.append(item)
    return {"business_id": business_id, "products": _capped(items)}


def _build_templates(db, caller, business_id):
    actor_id = caller.user_id or (
        caller.api_key.created_by_user_id if caller.api_key else None)
    q = (db.query(EmailTemplate)
         .filter(EmailTemplate.business_id == business_id,
                 EmailTemplate.deleted_at.is_(None))
         .order_by(EmailTemplate.name, EmailTemplate.id))
    rows = [t for t in q.all()
            if t.visibility == "shared"
            or t.created_by_user_id == actor_id]
    return {"business_id": business_id,
            "note": "Index only (no bodies/design). Use "
                    "crm_list_templates / crm_upsert_template for "
                    "content work.",
            "templates": _capped([{
                "id": t.id, "name": t.name, "subject": t.subject,
                "purpose": t.purpose, "category": t.category,
                "visibility": t.visibility,
                "variables": _json_list(t.variables),
                "preheader": t.preheader} for t in rows])}


def _build_brand_kit(db, caller, business_id):
    from .routers.email_design import _brand_dict
    kit = db.query(BusinessBrandKit).filter_by(
        business_id=business_id).first()
    brand = _brand_dict(kit, business_id, False)
    brand.pop("can_edit", None)
    footer = db.query(BusinessEmailFooter).filter_by(
        business_id=business_id).first()
    footer_out = None
    if footer:
        # Footer content is appended to outgoing email (public by
        # design); address/body stay out - minimal fields only.
        footer_out = {"enabled": footer.enabled,
                      "logo_url": footer.logo_url,
                      "links": _json_list(footer.links),
                      "legal_text": footer.legal_text}
    senders = []
    assignments = (db.query(EmailIdentityAssignment)
                   .filter_by(business_id=business_id,
                              user_id=None).all())
    for assignment in assignments:
        if not (assignment.is_default_campaign
                or assignment.is_default_transactional):
            continue
        identity = db.get(EmailIdentity, assignment.identity_id)
        if identity:
            senders.append({
                "from_name": identity.from_name,
                "from_email": identity.from_email,
                "default_campaign": assignment.is_default_campaign,
                "default_transactional":
                    assignment.is_default_transactional})
    return {"business_id": business_id, "brand_kit": brand,
            "footer": footer_out, "sender_defaults": senders}


def _build_finance_categories(db, caller, business_id):
    from .finance_ledger import serialize_category
    rows = (db.query(FinanceCategory)
            .filter(FinanceCategory.business_id == business_id,
                    FinanceCategory.deleted_at.is_(None))
            .order_by(FinanceCategory.kind, FinanceCategory.sort_order,
                      FinanceCategory.name, FinanceCategory.id).all())
    accounts = set()
    for model in (Payment, Expense):
        accounts |= {row[0] for row in db.query(model.account)
                     .filter(model.business_id == business_id)
                     .distinct().limit(MAX_ITEMS + 1).all() if row[0]}
    return {"business_id": business_id,
            "categories": _capped([serialize_category(db, c)
                                   for c in rows]),
            "accounts": sorted(accounts)[:MAX_ITEMS]}


def _build_automation_triggers(db, caller, business_id):
    from .automation_service import (ACTIONS, CONDITION_FIELDS, TRIGGERS,
                                     automation_templates)
    return {"business_id": business_id,
            "triggers": sorted(TRIGGERS),
            "actions": sorted(ACTIONS),
            "condition_fields": sorted(CONDITION_FIELDS),
            "built_in_templates": [{
                "key": t["key"], "name": t["name"],
                "description": t["description"],
                "trigger_type": t["trigger_type"]}
                for t in automation_templates()],
            "note": "Build graphs with crm_create_automation / "
                    "crm_create_automation_from_description, check with "
                    "crm_validate_automation + crm_simulate_automation "
                    "before crm_publish_automation (confirm tier)."}


def _build_me_permissions(db, caller, business_id):
    settings = mcp_service.get_mcp_settings(db)
    businesses = []
    all_permissions = sorted({p for perms in PERMISSIONS.values()
                              for p in perms if p != "*"})
    for bid, role in sorted(caller.roles.items()):
        business = db.get(Business, bid)
        if not business or business.deleted_at:
            continue
        permissions = all_permissions if role == "owner" else sorted(
            PERMISSIONS.get(role, set()))
        if caller.scopes is not None and "mcp" not in caller.scopes:
            permissions = [p for p in permissions
                           if f"crm:{p}" in caller.scopes
                           or p in caller.scopes]
        businesses.append({
            "id": bid, "name": business.name, "role": role,
            "permissions": permissions,
            "mcp_channel_enabled": mcp_service.channel_enabled(
                db, caller.source, bid, settings)})
    tiers = ["auto", "confirm"]
    if not caller.api_key and any(
            role in ("owner", "admin") for role in caller.roles.values()):
        tiers.append("admin-only")
    return {
        "credential": ("api_key" if caller.api_key else "user"),
        "user_id": caller.user_id,
        "api_key_id": caller.api_key.id if caller.api_key else None,
        "api_key_prefix": caller.api_key.prefix
        if caller.api_key else None,
        "bound_business_id": caller.business_id,
        "scopes": sorted(caller.scopes) if caller.scopes is not None
        else "user credential (per-business role permissions apply)",
        "businesses": businesses,
        "approval_tiers_you_can_satisfy": tiers,
        "mcp_master_enabled": settings.enabled,
        "mcp_external_enabled": settings.external_enabled,
    }


RESOURCE_REGISTRY: dict[str, ResourceDef] = {}


def _register_resource(**kwargs):
    definition = ResourceDef(**kwargs)
    if definition.group not in GROUP_LABELS:
        raise ValueError(f"Unknown group: {definition.group}")
    if definition.slug in RESOURCE_REGISTRY:
        raise ValueError(f"Duplicate resource: {definition.slug}")
    RESOURCE_REGISTRY[definition.slug] = definition
    return definition


_register_resource(
    slug="schema", group="contacts", scope="business.view",
    description="Business profile, custom fields, lifecycle stages, "
                "currencies, timezone.",
    uri_template="crm://business/{business_id}/schema",
    builder=_build_schema)
_register_resource(
    slug="pipelines", group="deals", scope="deals.view",
    description="Pipeline + stage definitions and exit reasons.",
    uri_template="crm://business/{business_id}/pipelines",
    builder=_build_pipelines)
_register_resource(
    slug="products", group="deals", scope="products.view",
    description="Products/plans/prices (integer minor units).",
    uri_template="crm://business/{business_id}/products",
    builder=_build_products)
_register_resource(
    slug="templates", group="email", scope="email.view",
    description="Shared template index (+ your own private ones): "
                "name/purpose/variables, no bodies.",
    uri_template="crm://business/{business_id}/templates",
    builder=_build_templates)
_register_resource(
    slug="brand-kit", group="email", scope="email.view",
    description="Brand kit colors/logo/font, footer summary, sender "
                "defaults (no credentials).",
    uri_template="crm://business/{business_id}/brand-kit",
    builder=_build_brand_kit)
_register_resource(
    slug="finance-categories", group="finance", scope="finance.view",
    description="Ledger categories + account names.",
    uri_template="crm://business/{business_id}/finance-categories",
    builder=_build_finance_categories)
_register_resource(
    slug="automation-triggers", group="automations",
    scope="automations.view",
    description="Trigger/action/condition catalog for building valid "
                "automation graphs.",
    uri_template="crm://business/{business_id}/automation-triggers",
    builder=_build_automation_triggers)
_register_resource(
    slug="me-permissions", group="reporting", scope=None,
    description="My businesses, roles, scopes and approval tiers I "
                "can satisfy.",
    uri_template="crm://me/permissions",
    builder=_build_me_permissions, business_scoped=False,
    group_toggle_exempt=True)

_URI_RE = re.compile(
    r"^crm://business/([^/]{1,64})/"
    r"(schema|pipelines|products|templates|brand-kit|"
    r"finance-categories|automation-triggers)$")


def _me_available(db, caller, definition) -> bool:
    settings = mcp_service.get_mcp_settings(db)
    if not settings.enabled or not settings.external_enabled:
        return False
    if caller.roles and not any(
            mcp_service.channel_enabled(db, caller.source, bid, settings)
            for bid in caller.roles):
        return False
    return _enabled(db, definition, caller.business_id)


def list_resources(db, caller) -> list:
    """Concrete URIs the caller may read (listed = could read)."""
    with mcp_service.settings_cache(db):
        return _list_resources(db, caller)


def _list_resources(db, caller) -> list:
    out = []
    names = {b.id: b.name for b in db.query(Business).filter(
        Business.id.in_(list(caller.roles) or ["-"])).all()}
    for definition in RESOURCE_REGISTRY.values():
        if not definition.business_scoped:
            if _me_available(db, caller, definition):
                out.append({"uri": definition.uri_template,
                            "name": definition.slug,
                            "description": definition.description,
                            "mimeType": "application/json"})
            continue
        for bid in _authorized(db, caller, definition):
            out.append({
                "uri": definition.uri_template.format(business_id=bid),
                "name": f"{definition.slug} ({names.get(bid, bid)})",
                "description": definition.description,
                "mimeType": "application/json"})
    return out


def list_resource_templates(db, caller) -> list:
    with mcp_service.settings_cache(db):
        return _list_resource_templates(db, caller)


def _list_resource_templates(db, caller) -> list:
    out = []
    for definition in RESOURCE_REGISTRY.values():
        available = _me_available(db, caller, definition) \
            if not definition.business_scoped \
            else bool(_authorized(db, caller, definition))
        if available:
            out.append({"uriTemplate": definition.uri_template,
                        "name": definition.slug,
                        "description": definition.description,
                        "mimeType": "application/json"})
    return out


def read_resource(db, caller, uri, request_id=None) -> dict:
    started = time.monotonic()
    if not isinstance(uri, str) or len(uri) > 300:
        raise ToolError("validation_failed", "uri must be a string",
                        status=422)
    if uri == "crm://me/permissions":
        definition = RESOURCE_REGISTRY["me-permissions"]
        try:
            if not _me_available(db, caller, definition):
                raise _reject_reason(db, caller, definition,
                                     caller.business_id)
            mcp_service._rate_check(caller, definition)
            data = definition.builder(db, caller, None)
        except ToolError as exc:
            _log(db, caller, definition, caller.business_id, False,
                 exc.code, started, {"uri": uri}, request_id)
            raise
        _log(db, caller, definition, caller.business_id, True, None,
             started, {"uri": uri}, request_id)
        return {"contents": [{"uri": uri,
                              "mimeType": "application/json",
                              "text": json.dumps(data, default=str)}]}
    match = _URI_RE.match(uri)
    if not match:
        raise ToolError("not_found", f"Unknown resource: {uri}",
                        status=404)
    business_id, slug = match.groups()
    definition = RESOURCE_REGISTRY[slug]
    try:
        if business_id not in caller.roles:
            # Cross-business / unknown business: no existence leak.
            raise ToolError("not_found", "Resource not found",
                            status=404)
        if business_id not in _authorized(db, caller, definition,
                                          business_id):
            raise _reject_reason(db, caller, definition, business_id)
        mcp_service._rate_check(caller, definition)
        data = definition.builder(db, caller, business_id)
    except ToolError as exc:
        _log(db, caller, definition, business_id
             if business_id in caller.roles else None, False, exc.code,
             started, {"uri": uri}, request_id)
        raise
    _log(db, caller, definition, business_id, True, None, started,
         {"uri": uri}, request_id)
    return {"contents": [{"uri": uri, "mimeType": "application/json",
                          "text": json.dumps(data, default=str)}]}


# --------------------------------------------------------------- prompts
def _biz_clause(args, business_id):
    if business_id:
        return f" for business_id={business_id}"
    if args.get("business"):
        return f" for the business matching '{args['business']}' " \
               f"(resolve it with crm_list_businesses if needed; " \
               f"never guess an id)"
    return " (ask which business, or use business_id='all' only where " \
           "the tool supports it)"


def _unavailable_note(unavailable):
    if not unavailable:
        return ""
    return ("\n\nNote: these tools are not available to this credential "
            "(disabled or out of scope): " + ", ".join(unavailable) +
            ". Skip those steps and say plainly what you could not "
            "check - never invent numbers.")


def _weekly_report(args, business_id, unavailable):
    weeks = args.get("weeks") or "1"
    return (
        f"Build a weekly report{_biz_clause(args, business_id)} "
        f"covering the last {weeks} week(s). Use only numbers returned "
        f"by tools - never invent counts or amounts.\n"
        f"1. crm_dashboard_summary for KPIs (revenue, MRR, deals, "
        f"tasks) and the comparison period.\n"
        f"2. crm_pipeline_funnel for stage counts/conversion/lost.\n"
        f"3. crm_revenue_report for collected revenue (payments are "
        f"the source of truth; money is integer minor units).\n"
        f"4. crm_email_performance for campaign/sequence rates.\n"
        f"5. crm_stuck_deals for deals with no next action.\n"
        f"Then write a one-page summary: headline numbers, what "
        f"changed vs the previous period, risks (stuck deals, overdue "
        f"amounts), and at most 5 recommended next actions. This is "
        f"read-only: do not create or change anything."
        + _unavailable_note(unavailable))


def _build_automation(args, business_id, unavailable):
    return (
        f"Build an automation{_biz_clause(args, business_id)} from "
        f"this description:\n\n{args['description']}\n\n"
        f"1. Read crm://business/{{id}}/automation-triggers first so "
        f"the graph only uses valid triggers/actions/conditions.\n"
        f"2. Call crm_create_automation_from_description with the "
        f"description. It saves a DRAFT only - it never publishes.\n"
        f"3. Run crm_validate_automation and fix every structured "
        f"error; then crm_simulate_automation on a sample contact if "
        f"one is available.\n"
        f"4. Show the user the trigger, conditions, steps, waits and "
        f"goal in plain language, including exactly who would be "
        f"enrolled and what would be sent.\n"
        f"5. STOP and ask the user before publishing. Only call "
        f"crm_publish_automation (confirm tier - show its preview) "
        f"after the user explicitly approves."
        + _unavailable_note(unavailable))


def _clean_contacts(args, business_id, unavailable):
    return (
        f"Clean up contacts{_biz_clause(args, business_id)}. Work in "
        f"preview-first steps; change nothing without showing exact "
        f"counts first.\n"
        f"1. crm_search_contacts to find likely duplicates (same "
        f"email/name/company), contacts missing email, and stale "
        f"lifecycle stages. Report counts and examples.\n"
        f"2. For duplicates, propose crm_merge_contacts per pair and "
        f"show its confirm preview (what moves, loser soft-deleted). "
        f"Confirm each merge with the user before executing.\n"
        f"3. For bulk fixes (tags, lifecycle, owner) use "
        f"crm_bulk_contacts with dry_run first, show found/not-found "
        f"counts, then its confirm preview. Never bulk-delete without "
        f"explicit user approval of the exact list.\n"
        f"4. Summarize what changed and what you deliberately left "
        f"alone. Suppression/unsubscribe status must never be removed "
        f"as part of cleanup."
        + _unavailable_note(unavailable))


def _campaign_plan(args, business_id, unavailable):
    audience = args.get("audience") or "the audience described in " \
                                       "the goal"
    return (
        f"Plan an email campaign{_biz_clause(args, business_id)}.\n"
        f"Goal: {args['goal']}\nAudience hint: {audience}\n\n"
        f"1. crm_preview_audience for the exact reachable count with "
        f"duplicate/suppressed/unsubscribed breakdown. Suppression is "
        f"always honored - report excluded counts, never include "
        f"suppressed recipients.\n"
        f"2. crm_create_campaign_draft with subject/preheader and "
        f"content (template or block design). Draft only.\n"
        f"3. crm_preview_campaign for render + checks (identity, "
        f"links, spam signals, DNS) and the pace plan: per-day pace, "
        f"account daily/warmup cap (lower wins), sending days and "
        f"finish estimate.\n"
        f"4. Present the plan: audience, subject, pace, finish date, "
        f"checks that failed. STOP before launch - do not call "
        f"crm_launch_campaign or crm_send_test_email until the user "
        f"explicitly approves (both are confirm tier; show previews)."
        + _unavailable_note(unavailable))


def _pipeline_review(args, business_id, unavailable):
    pipeline = f" pipeline '{args['pipeline']}'" \
        if args.get("pipeline") else ""
    return (
        f"Review the sales pipeline{_biz_clause(args, business_id)}"
        f"{pipeline}. Use only tool-returned numbers.\n"
        f"1. crm_list_pipelines for stage definitions, then "
        f"crm_pipeline_funnel for count/conversion/lost/avg-days/MRR "
        f"per stage.\n"
        f"2. crm_stuck_deals for idle deals and missing next actions.\n"
        f"3. crm_sales_forecast for the weighted forecast by close "
        f"date/owner.\n"
        f"4. crm_lost_reason_analysis for why deals are being lost.\n"
        f"Then give prioritized next actions (deal, owner, next step, "
        f"by when). Only create tasks with crm_create_task after the "
        f"user approves the list; do not move or close deals as part "
        f"of this review."
        + _unavailable_note(unavailable))


PROMPT_REGISTRY: dict[str, PromptDef] = {}


def _register_prompt(**kwargs):
    definition = PromptDef(**kwargs)
    if definition.group not in GROUP_LABELS:
        raise ValueError(f"Unknown group: {definition.group}")
    if definition.name in PROMPT_REGISTRY:
        raise ValueError(f"Duplicate prompt: {definition.name}")
    PROMPT_REGISTRY[definition.name] = definition
    return definition


_BIZ_ARG = {"name": "business",
            "description": "Business id (preferred) or name.",
            "required": False}

_register_prompt(
    name="weekly_report", group="reporting", scope="business.view",
    description="One-page weekly summary from dashboard, funnel, "
                "revenue, email and stuck deals (read-only).",
    arguments=[_BIZ_ARG,
               {"name": "weeks", "description": "Weeks to cover "
                "(default 1).", "required": False}],
    tools=("crm_dashboard_summary", "crm_pipeline_funnel",
           "crm_revenue_report", "crm_email_performance",
           "crm_stuck_deals"),
    builder=_weekly_report)
_register_prompt(
    name="build_automation", group="automations",
    scope="automations.edit",
    description="Draft an automation from a description, validate + "
                "simulate, ask before publish.",
    arguments=[{"name": "description",
                "description": "What the automation should do.",
                "required": True}, _BIZ_ARG],
    tools=("crm_create_automation_from_description",
           "crm_validate_automation", "crm_simulate_automation",
           "crm_publish_automation"),
    builder=_build_automation)
_register_prompt(
    name="clean_contacts", group="contacts", scope="contacts.view",
    description="Find duplicates/missing emails/stale lifecycle; "
                "preview merges and bulk fixes, confirm each step.",
    arguments=[_BIZ_ARG],
    tools=("crm_search_contacts", "crm_merge_contacts",
           "crm_bulk_contacts"),
    builder=_clean_contacts)
_register_prompt(
    name="campaign_plan", group="email", scope="email.edit",
    description="Audience preview, draft, checks and pace plan; "
                "stops before launch.",
    arguments=[{"name": "goal", "description": "Campaign goal.",
                "required": True},
               {"name": "audience",
                "description": "Audience hint (segment/tag/region).",
                "required": False}, _BIZ_ARG],
    tools=("crm_preview_audience", "crm_create_campaign_draft",
           "crm_preview_campaign", "crm_launch_campaign"),
    builder=_campaign_plan)
_register_prompt(
    name="pipeline_review", group="deals", scope="deals.view",
    description="Funnel + stuck deals + forecast + lost reasons -> "
                "prioritized next actions.",
    arguments=[_BIZ_ARG,
               {"name": "pipeline",
                "description": "Pipeline id or name (optional).",
                "required": False}],
    tools=("crm_list_pipelines", "crm_pipeline_funnel",
           "crm_stuck_deals", "crm_sales_forecast",
           "crm_lost_reason_analysis", "crm_create_task"),
    builder=_pipeline_review)


def list_prompts(db, caller) -> list:
    with mcp_service.settings_cache(db):
        return [{"name": p.name, "description": p.description,
                 "arguments": p.arguments}
                for p in PROMPT_REGISTRY.values()
                if _authorized(db, caller, p)]


def get_prompt(db, caller, name, arguments=None, request_id=None) -> dict:
    started = time.monotonic()
    if not isinstance(name, str):
        raise ToolError("validation_failed", "name must be a string",
                        status=422)
    definition = PROMPT_REGISTRY.get(name)
    if definition is None:
        raise ToolError("not_found", f"Unknown prompt: {name}",
                        status=404)
    args = arguments or {}
    business_id = None
    try:
        if not isinstance(args, dict):
            raise ToolError("validation_failed",
                            "arguments must be an object", status=422)
        allowed = {a["name"] for a in definition.arguments}
        unknown = set(args) - allowed
        if unknown:
            raise ToolError("validation_failed",
                            f"Unknown arguments: {sorted(unknown)}",
                            status=422)
        for spec in definition.arguments:
            value = args.get(spec["name"])
            if spec["required"] and (value is None
                                     or str(value).strip() == ""):
                raise ToolError(
                    "validation_failed",
                    f"Missing required argument: {spec['name']}",
                    status=422)
            if value is not None and not isinstance(value, (str, int)):
                raise ToolError(
                    "validation_failed",
                    f"Argument {spec['name']} must be a string",
                    status=422)
            if isinstance(value, str) and len(value) > 4000:
                raise ToolError(
                    "validation_failed",
                    f"Argument {spec['name']} is too long (max 4000)",
                    status=422)
        business_arg = args.get("business")
        if business_arg and str(business_arg) in caller.roles:
            business_id = str(business_arg)
        elif caller.business_id:
            business_id = caller.business_id
            if business_arg and str(business_arg) != business_id:
                # Bound credential + other business: no existence leak.
                raise ToolError("not_found", "Business not found",
                                status=404)
        authorized = _authorized(db, caller, definition, business_id)
        if not authorized:
            raise _reject_reason(db, caller, definition, business_id)
        mcp_service._rate_check(caller, definition)
        visible = {t.name for t in mcp_service.visible_tools(db, caller)}
        unavailable = [t for t in definition.tools if t not in visible]
        text = definition.builder(args, business_id, unavailable)
    except ToolError as exc:
        _log(db, caller, definition, business_id, False, exc.code,
             started, args if isinstance(args, dict) else {},
             request_id)
        raise
    _log(db, caller, definition, business_id, True, None, started,
         args, request_id)
    return {"description": definition.description,
            "messages": [{"role": "user",
                          "content": {"type": "text", "text": text}}]}


def all_resources() -> list:
    return list(RESOURCE_REGISTRY.values())


def all_prompts() -> list:
    return list(PROMPT_REGISTRY.values())


def get_toggle_definition(toggle_name: str):
    """ResourceDef/PromptDef for a ``resource:``/``prompt:`` toggle key
    (Settings -> MCP admin API), or None."""
    if not isinstance(toggle_name, str):
        return None
    if toggle_name.startswith("resource:"):
        return RESOURCE_REGISTRY.get(toggle_name.split(":", 1)[1])
    if toggle_name.startswith("prompt:"):
        return PROMPT_REGISTRY.get(toggle_name.split(":", 1)[1])
    return None
