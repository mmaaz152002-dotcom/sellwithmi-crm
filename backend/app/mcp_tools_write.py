"""MCP P2: contacts/companies/deals/pipelines write tools
(docs/MCP.md section 3.2-3.3, docs/MCP-PROMPTS.md P2) - 20 tools plus
the write side of crm_exit_reasons (registered in mcp_tools_read.py
as a dual-mode tool; its write handler lives here). Won-deal Paid
(2027-01-02) added crm_set_deal_payment_status here and payment_*
args on crm_mark_deal_won + crm_create_deal (into a Won stage),
over app/deal_payments.py.

Thin adapter rule: handlers reuse the existing router/service logic
(contacts create_cb/set_tags_lists/_bulk_for_business/merge rules,
public_api upsert_contact/find_contact_cb, deals build_line_items/
record_history/apply_won/apply_exit, automation emit_event, audit,
webhook queue) so validation, stage history, exit reasons, price
snapshots and automation events match the REST API exactly. Handlers
never commit - mcp_service.execute_tool owns the transaction, the
confirm/dry-run preview savepoint rollback, idempotency records,
toggles, scopes, tiers, rate limits, usage + audit logging.

Every write tool works on exactly one business (business_id required
when the caller can access several; "all" is rejected) and scopes
every reference to that business, so cross-business ids fail as
not_found / validation exactly as in REST. Outputs strip the same
minimal-PII fields as P1 reads (address/WhatsApp/LinkedIn/VAT/
billing/external ids, note/deal-description bodies).
"""
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func

from .audit import audit
from .automation_service import emit_event
from .contact_import import CB_FIELDS, PERSON_FIELDS
from .mcp_registry import ToolContext, ToolError, register_tool
from .models import (AutomationEnrollment, Company, Contact,
                     ContactBusiness, ContactList, ContactListMember,
                     ContactTag, Conversation, CustomField,
                     CustomFieldValue, Deal, DealLineItem, ExitReason,
                     Invoice, Membership, Note, Pipeline, PipelineStage,
                     Product, Segment, Subscription, Tag, TimelineEvent)
from .permissions import has_permission


def _now():
    return datetime.now(timezone.utc)


def _bad(message, details=None):
    return ToolError("validation_failed", message, status=422,
                     details=details or {})


def _not_found(label="Record"):
    return ToolError("not_found", f"{label} not found", status=404)


def _bid(ctx: ToolContext) -> str:
    """The single business a write applies to. Writes never aggregate
    across businesses, so "all"/unspecified with several authorized
    businesses is a validation error, not a guess."""
    if ctx.business_id and ctx.business_id in ctx.business_ids:
        return ctx.business_id
    if len(ctx.business_ids) == 1:
        return ctx.business_ids[0]
    raise _bad("business_id is required: write tools act on exactly "
               "one business")


def _actor(ctx):
    return ctx.actor_user_id


def _membership(ctx, business_id):
    """Transient membership for router helpers that read .user_id/.role
    (bulk contacts). Never added to the session."""
    return Membership(user_id=_actor(ctx), business_id=business_id,
                      role=ctx.roles.get(business_id) or "viewer")


def _require(ctx, business_id, permission):
    """Secondary permission beyond the tool scope (e.g. bulk delete
    inside a contacts.edit tool): role AND API-key scope, like P1."""
    if not has_permission(ctx.roles.get(business_id) or "", permission):
        raise ToolError("forbidden_permission",
                        f"Missing permission {permission} for this "
                        f"action.", status=403)
    if ctx.scopes is not None and "mcp" not in ctx.scopes and \
            f"crm:{permission}" not in ctx.scopes and \
            permission not in ctx.scopes:
        raise ToolError("forbidden_scope",
                        f"Credential is missing scope crm:{permission} "
                        f"for this action.", status=403)


def _parse(model, data, label="arguments"):
    try:
        return model(**data)
    except ValidationError as exc:
        errors = [{"field": ".".join(str(p) for p in e["loc"]),
                   "message": e["msg"]} for e in exc.errors()[:20]]
        raise _bad(f"Invalid {label}: "
                   + "; ".join(f"{e['field']}: {e['message']}"
                               for e in errors),
                   {"errors": errors}) from exc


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


def _str_list(args, key, max_items=5000):
    value = args.get(key)
    if value is None:
        return []
    if (not isinstance(value, list) or len(value) > max_items
            or any(not isinstance(v, str) for v in value)):
        raise _bad(f"{key} must be a list of at most {max_items} strings")
    return list(dict.fromkeys(v for v in value if v))


def _enum(args, key, allowed, default=None, required=False):
    value = args.get(key, default)
    if value is None and required:
        raise _bad(f"{key} is required")
    if value is not None and value not in allowed:
        raise _bad(f"{key} must be one of {sorted(allowed)}")
    return value


# ------------------------------------------------------------ serializers
_CONTACT_STRIP = ("address", "whatsapp", "linkedin", "avatar_url",
                  "external_id", "external_source")
_COMPANY_STRIP = ("address", "vat_id", "billing_name", "billing_email",
                  "billing_address", "external_id", "external_source")


def _contact_out(db, cb, **extra):
    from .routers.contacts import serialize_cb
    out = {k: v for k, v in serialize_cb(db, cb).items()
           if k not in _CONTACT_STRIP}
    return {**out, **extra}


def _company_out(db, comp, **extra):
    from .routers.contacts import serialize_company
    out = {k: v for k, v in serialize_company(db, comp).items()
           if k not in _COMPANY_STRIP}
    return {**out, **extra}


def _deal_out(db, deal, detail=True, **extra):
    from .routers.deals import serialize_deal
    out = serialize_deal(db, deal, detail=detail)
    out.pop("description", None)
    out.pop("exit_note", None)
    for note in out.get("notes", []):
        note.pop("body", None)
    for exit_row in out.get("exits", []):
        exit_row.pop("note", None)
    return {**out, **extra}


def _product_out(product, **extra):
    from .routers.deals import serialize_product
    out = serialize_product(product)
    out.pop("external_price_id", None)
    return {**out, **extra}


# ------------------------------------------------------------ schemas
def _s(desc):
    return {"type": "string", "description": desc}


def _i(desc):
    return {"type": "integer", "description": desc}


def _b(desc):
    return {"type": "boolean", "description": desc}


def _arr(desc, items=None):
    return {"type": "array", "description": desc,
            "items": items or {"type": "string"}}


_BID = {"business_id": _s(
    "Business id this write applies to (required when the caller can "
    "access several businesses; writes never span businesses). API "
    "keys are bound to one business.")}
_CONTACT_FIELDS = {
    "first_name": _s("First name."), "last_name": _s("Last name."),
    "email": _s("Email (find-or-create key)."),
    "phone": _s("Phone."), "whatsapp": _s("WhatsApp number."),
    "job_title": _s("Job title."), "address": _s("Address."),
    "city": _s("City."), "country": _s("Country."),
    "language": _s("Language code."), "timezone": _s("Timezone."),
    "website": _s("Website URL."), "linkedin": _s("LinkedIn URL."),
    "avatar_url": _s("Avatar URL."),
    "company_id": _s("Company id in this business."),
    "company_name": _s("Company name (find-or-create in this business)."),
    "company_domain": _s("Company domain for find-or-create."),
    "company_role": _s("Role in the company."),
    "lifecycle_stage": _s("lead|mql|sql|opportunity|customer|churned|"
                          "partner."),
    "lead_score": _i("Lead score 0-1000."),
    "email_status": _s("subscribed|unsubscribed|bounced|complained|"
                       "suppressed|pending."),
    "consent_status": _s("unknown|granted|withdrawn|denied|pending."),
    "consent_source": _s("Where consent was captured."),
    "owner_user_id": _s("Owner user id (must be a business member)."),
    "source": _s("Lead source."),
    "external_id": _s("External system id (unique per source+business)."),
    "external_source": _s("External system name."),
    "tag_ids": _arr("Tag ids in this business (replace on update)."),
    "list_ids": _arr("List ids in this business (replace on update)."),
    "tag_names": _arr("Tag names (inline-created, added)."),
    "list_names": _arr("List names (inline-created, added)."),
    "custom_fields": {"type": "object",
                      "description": "Custom field key -> value."},
}
_COMPANY_FIELDS = {
    "name": _s("Company name."), "domain": _s("Domain (dedupe key)."),
    "industry": _s("Industry."), "size": _s("Company size."),
    "country": _s("Country."), "city": _s("City."),
    "address": _s("Address."), "website": _s("Website URL."),
    "vat_id": _s("VAT id."), "billing_name": _s("Billing name."),
    "billing_email": _s("Billing email."),
    "billing_address": _s("Billing address."),
    "owner_user_id": _s("Owner user id (must be a business member)."),
    "external_id": _s("External system id."),
    "external_source": _s("External system name."),
}
_LINE_ITEM = {"type": "object", "description":
              "Line item {product_id?, name?, quantity, "
              "unit_price_minor?, interval?, discount_percent, "
              "setup_fee_minor?, trial_days?}; prices snapshot from "
              "the product when omitted. Money is integer minor units."}
_DEAL_FIELDS = {
    "title": _s("Deal title."), "description": _s("Description."),
    "contact_business_id": _s("Contact-business id in this business."),
    "company_id": _s("Company id in this business."),
    "owner_user_id": _s("Owner user id (must be a business member)."),
    "currency": _s("3-letter currency code, e.g. EUR."),
    "probability": _i("Win probability 0-100."),
    "expected_close_date": _s("ISO date/datetime."),
    "source": _s("Deal source."), "next_action": _s("Next action text."),
    "next_action_date": _s("ISO date/datetime."),
    "tag_ids": _arr("Tag ids in this business."),
    "line_items": _arr("Product/custom line items with price snapshots.",
                       _LINE_ITEM),
}


def _reg(name, group, scope, tier, description, props, handler,
         preview=None, required=(), rate=None):
    register_tool(
        name=name, group=group, read_write="write", scope=scope,
        approval_tier=tier, tier_floor=tier, default_enabled=True,
        description=description,
        input_schema={"type": "object",
                      "properties": {**_BID, **props},
                      "required": list(required),
                      "additionalProperties": False},
        handler=handler, preview_handler=preview,
        rate_limit_per_minute=rate)


def _contact_payload(args, extra_keys=()):
    keys = set(_CONTACT_FIELDS) | set(extra_keys)
    return {k: v for k, v in args.items() if k in keys}


def _resolve_company_ref(db, business_id, data):
    """company_id validated, or company_name/domain find-or-create
    (public-API semantics). Mutates data to carry company_id only.
    Returns the company or None. Preview callers run in a rolled-back
    savepoint, so a would-create never persists."""
    from .routers.public_api import _resolve_company
    comp = _resolve_company(db, business_id, data)
    for key in ("company_name", "company_domain", "company_external_id"):
        data.pop(key, None)
    if comp is not None:
        data["company_id"] = comp.id
    return comp


def _tag_list_ids(db, business_id, data):
    """tag_ids/list_ids + inline-created tag_names/list_names merged."""
    from .routers.public_api import _list_ids_by_names, _tag_ids_by_names
    tag_ids = data.pop("tag_ids", None)
    list_ids = data.pop("list_ids", None)
    tag_names = data.pop("tag_names", None) or []
    list_names = data.pop("list_names", None) or []
    if tag_names:
        tag_ids = sorted(set(tag_ids or []) | set(
            _tag_ids_by_names(db, business_id, tag_names)))
    if list_names:
        list_ids = sorted(set(list_ids or []) | set(
            _list_ids_by_names(db, business_id, list_names)))
    return tag_ids, list_ids


# ================================================================ contacts
def _create_contact_parse(ctx, args):
    from .routers.contacts import ContactIn
    business_id = _bid(ctx)
    data = _contact_payload(args)
    body = _parse(ContactIn, {k: v for k, v in data.items()
                              if k not in ("company_name", "company_domain",
                                           "tag_names", "list_names")})
    data = {**data, **body.model_dump(exclude_unset=True)}
    return business_id, data


def _create_contact_preview(ctx, args):
    from .routers.public_api import find_contact_cb
    business_id, data = _create_contact_parse(ctx, args)
    error = _bulk_row_error(ctx, business_id, data)
    if error:
        raise _bad(error)
    existing = find_contact_cb(ctx.db, business_id, data)
    return {"business_id": business_id,
            "action": "return_existing" if existing
            and not existing.deleted_at else "create",
            "existing_contact_business_id":
                existing.id if existing and not existing.deleted_at
                else None,
            "restores_deleted": bool(existing and existing.deleted_at),
            "lifecycle_stage": data.get("lifecycle_stage", "lead")}


def _create_contact(ctx, args):
    from .routers.contacts import create_cb
    from .routers.public_api import find_contact_cb
    business_id, data = _create_contact_parse(ctx, args)
    existing = find_contact_cb(ctx.db, business_id, data)
    if existing and not existing.deleted_at:
        # Find-or-create by email/external id: idempotent, no update.
        return _contact_out(ctx.db, existing, created=False,
                            found_existing=True)
    comp = _resolve_company_ref(ctx.db, business_id, data)
    tag_ids, list_ids = _tag_list_ids(ctx.db, business_id, data)
    data["tag_ids"] = tag_ids or []
    data["list_ids"] = list_ids or []
    cb = create_cb(ctx.db, business_id, _actor(ctx), data)
    emit_event(ctx.db, business_id, "contact_created",
               {"contact_business_id": cb.id,
                "lifecycle_stage": cb.lifecycle_stage},
               event_key=f"contact_created:{cb.id}", actor_id=_actor(ctx))
    for tid in data["tag_ids"]:
        emit_event(ctx.db, business_id, "tag_added",
                   {"contact_business_id": cb.id, "tag_id": tid},
                   event_key=f"tag_added:{cb.id}:{tid}:create",
                   actor_id=_actor(ctx))
    for lid in data["list_ids"]:
        emit_event(ctx.db, business_id, "list_added",
                   {"contact_business_id": cb.id, "list_id": lid},
                   event_key=f"list_added:{cb.id}:{lid}:create",
                   actor_id=_actor(ctx))
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="contact.create", entity_type="contact", entity_id=cb.id,
          details={"via": ctx.source})
    ctx.db.flush()
    return _contact_out(ctx.db, cb, created=True, found_existing=False)


def _update_contact_parse(ctx, args):
    from .routers.contacts import ContactPatch, get_cb
    business_id = _bid(ctx)
    cb_id = _str(args, "contact_business_id", 64, required=True)
    cb = get_cb(ctx.db, business_id, cb_id)
    data = _contact_payload(args)
    body = _parse(ContactPatch, {k: v for k, v in data.items()
                                 if k not in ("company_name",
                                              "company_domain",
                                              "tag_names", "list_names")})
    data = {**data, **body.model_dump(exclude_unset=True)}
    return business_id, cb, data


def _update_contact_preview(ctx, args):
    business_id, cb, data = _update_contact_parse(ctx, args)
    error = _bulk_row_error(ctx, business_id, data)
    if error:
        raise _bad(error)
    return {"business_id": business_id, "contact_business_id": cb.id,
            "fields": sorted(data.keys())}


def _update_contact(ctx, args):
    from .api_service import queue_webhook_event
    from .routers.contacts import (check_company, check_owner, event,
                                   lists_of, set_custom, set_tags_lists,
                                   tags_of, validate_cb_values)
    business_id, cb, data = _update_contact_parse(ctx, args)
    old_lifecycle = cb.lifecycle_stage
    old_tags = {t.id for t in tags_of(ctx.db, cb.id)}
    old_lists = {l.id for l in lists_of(ctx.db, cb.id)}
    validate_cb_values(data)
    check_owner(ctx.db, business_id, data.get("owner_user_id"))
    if data.get("company_name") or data.get("company_domain"):
        _resolve_company_ref(ctx.db, business_id, data)
    else:
        data.pop("company_name", None); data.pop("company_domain", None)
        if "company_id" in data:
            check_company(ctx.db, business_id, data["company_id"])
    person = cb.contact
    if data.get("email"):
        clash = (ctx.db.query(Contact)
                 .filter(func.lower(Contact.email)
                         == data["email"].lower(),
                         Contact.id != person.id).first())
        if clash:
            raise HTTPException(409, "Another person already uses "
                                     "this email")
        data["email"] = data["email"].lower()
    tag_ids, list_ids = _tag_list_ids(ctx.db, business_id, data)
    # tag_names/list_names add to existing memberships; explicit
    # tag_ids/list_ids replace them (REST patch semantics).
    if args.get("tag_names") and not args.get("tag_ids"):
        tag_ids = sorted(set(tag_ids or []) | old_tags)
    if args.get("list_names") and not args.get("list_ids"):
        list_ids = sorted(set(list_ids or []) | old_lists)
    custom = data.pop("custom_fields", None)
    for key in PERSON_FIELDS:
        if key in data:
            setattr(person, key, data[key])
    for key in CB_FIELDS:
        if key in data:
            setattr(cb, key, data[key])
    if data.get("consent_status") == "granted":
        cb.consent_at = _now()
    ctx.db.flush()
    if tag_ids is not None or list_ids is not None:
        set_tags_lists(ctx.db, business_id, cb, tag_ids, list_ids)
    if custom:
        set_custom(ctx.db, business_id, cb, custom)
    event(ctx.db, business_id, cb.id, _actor(ctx), "contact_updated",
          "Contact updated", {"fields": sorted(data.keys())})
    if cb.lifecycle_stage != old_lifecycle:
        emit_event(ctx.db, business_id, "lifecycle_changed",
                   {"contact_business_id": cb.id,
                    "lifecycle_stage": cb.lifecycle_stage},
                   event_key=f"lifecycle:{cb.id}:{old_lifecycle}->"
                             f"{cb.lifecycle_stage}:{_now().isoformat()}",
                   actor_id=_actor(ctx))
    for tid in {t.id for t in tags_of(ctx.db, cb.id)} - old_tags:
        emit_event(ctx.db, business_id, "tag_added",
                   {"contact_business_id": cb.id, "tag_id": tid},
                   event_key=f"tag_added:{cb.id}:{tid}:"
                             f"{_now().isoformat()}",
                   actor_id=_actor(ctx))
    for lid in {l.id for l in lists_of(ctx.db, cb.id)} - old_lists:
        emit_event(ctx.db, business_id, "list_added",
                   {"contact_business_id": cb.id, "list_id": lid},
                   event_key=f"list_added:{cb.id}:{lid}:"
                             f"{_now().isoformat()}",
                   actor_id=_actor(ctx))
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="contact.update", entity_type="contact", entity_id=cb.id,
          details={"via": ctx.source, "fields": sorted(data.keys())})
    queue_webhook_event(ctx.db, business_id, "contact.updated",
                        {"contact_business_id": cb.id,
                         "fields": sorted(data.keys())},
                        event_id=f"contact.updated:{cb.id}:"
                                 f"{_now().isoformat()}")
    ctx.db.flush()
    return _contact_out(ctx.db, cb, updated=True)


def _contact_links(db, business_id, cb_id):
    def count(model, **filters):
        return db.query(func.count(model.id)).filter_by(
            business_id=business_id, contact_business_id=cb_id,
            **filters).scalar() or 0
    deals = db.query(Deal).filter_by(
        business_id=business_id, contact_business_id=cb_id).filter(
        Deal.deleted_at.is_(None))
    return {
        "deals": deals.count(),
        "open_deals": deals.filter(Deal.status == "open").count(),
        "subscriptions": count(Subscription),
        "invoices": count(Invoice),
        "conversations": count(Conversation),
        "notes": count(Note),
        "tags": count(ContactTag),
        "lists": count(ContactListMember),
        "timeline_events": count(TimelineEvent),
    }


def _delete_contact_preview(ctx, args):
    from .routers.contacts import get_cb
    business_id = _bid(ctx)
    cb = get_cb(ctx.db, business_id,
                _str(args, "contact_business_id", 64, required=True))
    return {"business_id": business_id, "contact_business_id": cb.id,
            "name": f"{cb.contact.first_name} "
                    f"{cb.contact.last_name}".strip() or cb.contact.email,
            "soft_delete": True,
            "linked": _contact_links(ctx.db, business_id, cb.id)}


def _delete_contact(ctx, args):
    from .api_service import queue_webhook_event
    from .email_service import stop_enrollments
    from .routers.contacts import event, get_cb
    business_id = _bid(ctx)
    cb = get_cb(ctx.db, business_id,
                _str(args, "contact_business_id", 64, required=True))
    linked = _contact_links(ctx.db, business_id, cb.id)
    cb.deleted_at = _now()
    stop_enrollments(ctx.db, cb, "manual")
    ctx.db.query(AutomationEnrollment).filter(
        AutomationEnrollment.contact_business_id == cb.id,
        AutomationEnrollment.status.in_(("active", "waiting"))).update(
        {"status": "stopped", "due_at": None},
        synchronize_session=False)
    event(ctx.db, business_id, cb.id, _actor(ctx), "contact_deleted",
          "Contact deleted (soft)")
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="contact.delete", entity_type="contact", entity_id=cb.id,
          details={"via": ctx.source})
    queue_webhook_event(ctx.db, business_id, "contact.deleted",
                        {"contact_business_id": cb.id},
                        event_id=f"contact.deleted:{cb.id}:"
                                 f"{cb.deleted_at.isoformat()}")
    ctx.db.flush()
    return {"ok": True, "contact_business_id": cb.id,
            "soft_deleted": True, "linked": linked}


def _bulk_upsert_parse(ctx, args):
    from .routers.public_api import ContactApiIn
    business_id = _bid(ctx)
    rows = args.get("contacts")
    if not isinstance(rows, list) or not rows:
        raise _bad("contacts must be a non-empty list")
    if len(rows) > 500:
        raise _bad("bulk upsert is capped at 500 contacts per call")
    policy = _enum(args, "conflict_policy",
                   {"last_write", "skip_older"}, "last_write")
    parsed = []
    for row in rows:
        if not isinstance(row, dict):
            parsed.append(None)
            continue
        try:
            parsed.append(_parse(ContactApiIn, row, "contact row")
                          .model_dump(exclude_unset=True))
        except ToolError as exc:
            parsed.append(exc)
    return business_id, parsed, policy


def _bulk_row_error(ctx, business_id, data):
    """Reference validation the upsert would hit, without writing."""
    from .routers.contacts import (check_company, check_owner,
                                   validate_cb_values)
    try:
        validate_cb_values(data)
        check_owner(ctx.db, business_id, data.get("owner_user_id"))
        if data.get("company_id"):
            check_company(ctx.db, business_id, data["company_id"])
        for key, model, label in (("tag_ids", Tag, "Tag"),
                                  ("list_ids", ContactList, "List")):
            ids = data.get(key) or []
            if ids:
                valid = {r.id for r in ctx.db.query(model).filter(
                    model.business_id == business_id,
                    model.id.in_(ids)).all()}
                if set(ids) - valid:
                    return f"{label} not found in this business"
        custom = data.get("custom_fields") or {}
        if custom:
            known = {f.key for f in ctx.db.query(CustomField)
                     .filter_by(business_id=business_id).all()}
            unknown = set(custom) - known
            if unknown:
                return f"Unknown custom field: {sorted(unknown)[0]}"
    except HTTPException as exc:
        return str(exc.detail)
    return None


def _bulk_upsert_preview(ctx, args):
    from .routers.public_api import find_contact_cb
    business_id, parsed, policy = _bulk_upsert_parse(ctx, args)
    counts = {"requested": len(parsed), "would_create": 0,
              "would_update": 0, "would_skip": 0, "would_fail": 0}
    errors, seen = [], set()
    for index, data in enumerate(parsed):
        if data is None or isinstance(data, ToolError):
            counts["would_fail"] += 1
            errors.append({"index": index, "error":
                           data.message if isinstance(data, ToolError)
                           else "row must be an object"})
            continue
        error = _bulk_row_error(ctx, business_id, data)
        if error:
            counts["would_fail"] += 1
            errors.append({"index": index, "error": error})
            continue
        key = (data.get("external_source"), data.get("external_id")) \
            if data.get("external_id") else \
            ("email", (data.get("email") or "").lower()) \
            if data.get("email") else None
        existing = find_contact_cb(ctx.db, business_id, data)
        if key and key in seen:
            counts["would_update"] += 1  # updates the row just created
        elif existing:
            client_updated = data.get("client_updated_at")
            if policy == "skip_older" and client_updated and \
                    existing.updated_at and \
                    (existing.updated_at.replace(
                        tzinfo=existing.updated_at.tzinfo
                        or timezone.utc)
                     > client_updated.replace(
                        tzinfo=client_updated.tzinfo or timezone.utc)):
                counts["would_skip"] += 1
            else:
                counts["would_update"] += 1
        else:
            counts["would_create"] += 1
        if key:
            seen.add(key)
    return {"business_id": business_id, "conflict_policy": policy,
            **counts, "errors": errors[:50]}


def _bulk_upsert(ctx, args):
    from .routers.public_api import upsert_contact
    business_id, parsed, policy = _bulk_upsert_parse(ctx, args)
    results, counts = [], {"created": 0, "updated": 0, "skipped": 0,
                           "failed": 0}
    for index, data in enumerate(parsed):
        if data is None or isinstance(data, ToolError):
            counts["failed"] += 1
            results.append({"index": index, "status": "failed",
                            "error": data.message
                            if isinstance(data, ToolError)
                            else "row must be an object"})
            continue
        savepoint = ctx.db.begin_nested()
        try:
            cb, action = upsert_contact(ctx.db, business_id, data, policy)
            ctx.db.flush()
            savepoint.commit()
            counts[action] += 1
            results.append({"index": index, "status": action,
                            "contact_business_id": cb.id})
        except Exception as exc:  # per-row failure, honest report
            savepoint.rollback()
            ctx.db.expire_all()
            counts["failed"] += 1
            message = str(exc.detail) if isinstance(exc, HTTPException) \
                else "row failed validation"
            results.append({"index": index, "status": "failed",
                            "error": message})
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="contact.bulk_upsert", entity_type="contact",
          details={"via": ctx.source, **counts})
    ctx.db.flush()
    return {"business_id": business_id, "conflict_policy": policy,
            "requested": len(parsed), **counts, "results": results}


_BULK_ACTIONS = {"add_tag", "remove_tag", "add_list", "remove_list",
                 "set_lifecycle", "assign_owner", "delete"}


def _bulk_contacts_parse(ctx, args):
    business_id = _bid(ctx)
    action = _enum(args, "action", _BULK_ACTIONS, required=True)
    ids = _str_list(args, "contact_business_ids", 5000)
    if not ids:
        raise _bad("contact_business_ids must be a non-empty list")
    params = {}
    for key in ("tag_id", "tag_name", "list_id", "list_name",
                "owner_user_id", "lifecycle_stage"):
        value = _str(args, key, 200)
        if value is not None:
            params[key] = value
    if args.get("clear_owner") is not None:
        if not isinstance(args["clear_owner"], bool):
            raise _bad("clear_owner must be a boolean")
        params["clear_owner"] = args["clear_owner"]
    if action == "delete":
        _require(ctx, business_id, "contacts.delete")
        # The MCP confirm token is the count confirmation; the preview
        # shows the exact count before it is issued.
        params["confirm_count"] = len(ids)
    return business_id, action, ids, params


def _bulk_contacts_preview(ctx, args):
    from .routers.contacts import BulkError, _bulk_prepare
    business_id, action, ids, params = _bulk_contacts_parse(ctx, args)
    # _bulk_prepare validates the target (and inline-creates a missing
    # tag/list); the preview savepoint rollback undoes any creation.
    try:
        target = _bulk_prepare(ctx.db, business_id, action, params)
    except BulkError as exc:
        raise _bad(exc.message) from exc
    found = {r[0] for r in ctx.db.query(ContactBusiness.id).filter(
        ContactBusiness.business_id == business_id,
        ContactBusiness.id.in_(ids),
        ContactBusiness.deleted_at.is_(None)).all()}
    preview = {"business_id": business_id, "action": action,
               "requested": len(ids), "found": len(found),
               "not_found": len(ids) - len(found),
               "contact_business_ids_sample": ids[:50]}
    if target.get("tag"):
        preview["tag"] = {"id": target["tag"].id,
                          "name": target["tag"].name}
        have = ctx.db.query(func.count(ContactTag.id)).filter(
            ContactTag.tag_id == target["tag"].id,
            ContactTag.contact_business_id.in_(ids)).scalar() or 0
        preview["already_tagged"] = have
    elif action == "add_tag":
        preview["would_create_tag"] = params.get("tag_name")
    if target.get("list"):
        preview["list"] = {"id": target["list"].id,
                           "name": target["list"].name}
        have = ctx.db.query(func.count(ContactListMember.id)).filter(
            ContactListMember.list_id == target["list"].id,
            ContactListMember.contact_business_id.in_(ids)).scalar() or 0
        preview["already_in_list"] = have
    elif action == "add_list":
        preview["would_create_list"] = params.get("list_name")
    if action == "set_lifecycle":
        preview["lifecycle_stage"] = params.get("lifecycle_stage")
    if action == "assign_owner":
        preview["owner_user_id"] = target.get("owner_user_id")
    if action == "delete":
        preview["soft_delete"] = True
    return preview


def _bulk_contacts(ctx, args):
    from .routers.contacts import _bulk_for_business, _bulk_response
    business_id, action, ids, params = _bulk_contacts_parse(ctx, args)
    report = _bulk_for_business(ctx.db, business_id,
                                _membership(ctx, business_id), ids,
                                action, params, strict=True)
    ctx.db.flush()
    return _bulk_response(action, [report])


def _manage_named(ctx, args, kind):
    """Tags/lists: create (idempotent), rename, attach/detach many
    contacts (bulk engine: events + per-contact report), delete."""
    from .routers.contacts import (ListIn, TagIn, _bulk_for_business,
                                   _bulk_response, find_by_name_ci,
                                   serialize_list, serialize_tag)
    business_id = _bid(ctx)
    model = Tag if kind == "tag" else ContactList
    serialize = serialize_tag if kind == "tag" else serialize_list
    action = _enum(args, "action",
                   {"create", "rename", "attach", "detach", "delete"},
                   required=True)
    row = None
    row_id = _str(args, f"{kind}_id", 64)
    name = _str(args, "name", 200)
    if row_id:
        row = ctx.db.query(model).filter_by(
            id=row_id, business_id=business_id).first()
        if not row:
            raise _not_found(kind.title())
    if action == "create":
        if not name:
            raise _bad("name is required")
        existing = find_by_name_ci(ctx.db, model, business_id, name)
        if existing:
            return {**serialize(ctx.db, existing), "created": False,
                    "business_id": business_id}
        if kind == "tag":
            body = _parse(TagIn, {"name": name,
                                  **({"color": args["color"]}
                                     if args.get("color") else {})})
        else:
            body = _parse(ListIn, {"name": name,
                                   "description":
                                       _str(args, "description", 500)})
        row = model(business_id=business_id, **body.model_dump())
        ctx.db.add(row); ctx.db.flush()
        audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
              action=f"{kind}.create", entity_type=kind, entity_id=row.id,
              details={"via": ctx.source})
        return {**serialize(ctx.db, row), "created": True,
                "business_id": business_id}
    if action in ("attach", "detach"):
        ids = _str_list(args, "contact_business_ids", 5000)
        if not ids:
            raise _bad("contact_business_ids must be a non-empty list")
        if not row and not name:
            raise _bad(f"{kind}_id or name is required")
        params = {f"{kind}_id": row.id} if row else {f"{kind}_name": name}
        report = _bulk_for_business(
            ctx.db, business_id, _membership(ctx, business_id), ids,
            f"{'add' if action == 'attach' else 'remove'}_{kind}",
            params, strict=True)
        ctx.db.flush()
        return _bulk_response(f"{action}_{kind}", [report])
    if not row:
        if not name:
            raise _bad(f"{kind}_id or name is required")
        row = find_by_name_ci(ctx.db, model, business_id, name)
        if not row:
            raise _not_found(kind.title())
    if action == "rename":
        new_name = _str(args, "new_name", 200, required=True)
        clash = find_by_name_ci(ctx.db, model, business_id, new_name)
        if clash and clash.id != row.id:
            raise HTTPException(409, f"{kind.title()} name already exists")
        row.name = new_name
        if kind == "tag" and args.get("color"):
            row.color = _parse(TagIn, {"name": new_name,
                                       "color": args["color"]}).color
        if kind == "list" and "description" in args:
            row.description = _str(args, "description", 500)
        ctx.db.flush()
        audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
              action=f"{kind}.rename", entity_type=kind, entity_id=row.id,
              details={"via": ctx.source})
        return {**serialize(ctx.db, row), "business_id": business_id}
    # delete: memberships go with it, contacts themselves untouched
    member_model = ContactTag if kind == "tag" else ContactListMember
    removed = ctx.db.query(member_model).filter_by(
        **{f"{kind}_id": row.id}).delete(synchronize_session=False)
    ctx.db.delete(row); ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action=f"{kind}.delete", entity_type=kind, entity_id=row_id,
          details={"via": ctx.source, "memberships_removed": removed})
    return {"ok": True, "deleted": True, "business_id": business_id,
            "memberships_removed": removed}


def _manage_named_preview(kind):
    def preview(ctx, args):
        business_id = _bid(ctx)
        action = _enum(args, "action",
                       {"create", "rename", "attach", "detach", "delete"},
                       required=True)
        out = {"business_id": business_id, "action": action,
               "name": _str(args, "name", 200)}
        if action in ("attach", "detach"):
            ids = _str_list(args, "contact_business_ids", 5000)
            found = ctx.db.query(func.count(ContactBusiness.id)).filter(
                ContactBusiness.business_id == business_id,
                ContactBusiness.id.in_(ids or ["-"]),
                ContactBusiness.deleted_at.is_(None)).scalar() or 0
            out.update(requested=len(ids), found=found,
                       not_found=len(ids) - found)
        return out
    return preview


_SEGMENT_FIELDS = {"lifecycle_stage", "email_status", "lead_score",
                   "source", "owner_user_id", "company_id", "country",
                   "city", "language", "tag_id", "list_id"}
_SEGMENT_OPS = {"eq", "neq", "contains", "gte", "lte", "in"}


def _validate_segment_rules(db, business_id, rules):
    if not isinstance(rules, dict):
        raise _bad("rules must be an object {match, conditions}")
    if rules.get("match", "all") not in ("all", "any"):
        raise _bad("rules.match must be 'all' or 'any'")
    conditions = rules.get("conditions") or []
    if not isinstance(conditions, list) or len(conditions) > 50:
        raise _bad("rules.conditions must be a list of at most 50")
    for cond in conditions:
        if not isinstance(cond, dict) \
                or cond.get("field") not in _SEGMENT_FIELDS:
            raise _bad(f"segment condition field must be one of "
                       f"{sorted(_SEGMENT_FIELDS)}")
        if cond.get("op", "eq") not in _SEGMENT_OPS:
            raise _bad(f"segment condition op must be one of "
                       f"{sorted(_SEGMENT_OPS)}")
        if "value" not in cond:
            raise _bad("segment condition value is required")
        # Referenced rows must belong to this business.
        ref = {"tag_id": Tag, "list_id": ContactList,
               "company_id": Company}.get(cond["field"])
        if ref and cond.get("value"):
            row = db.query(ref).filter_by(
                id=str(cond["value"]), business_id=business_id).first()
            if not row:
                raise _bad(f"{cond['field']} not found in this business")
        if cond["field"] == "owner_user_id" and cond.get("value"):
            if not db.query(Membership).filter_by(
                    business_id=business_id,
                    user_id=str(cond["value"])).first():
                raise _bad("owner_user_id is not a member of this "
                           "business")
    return {"match": rules.get("match", "all"), "conditions": conditions}


def _segment_out(db, segment, **extra):
    from .routers.contacts import segment_count
    rules = json.loads(segment.rules or "{}")
    return {"id": segment.id, "business_id": segment.business_id,
            "name": segment.name, "rules": rules,
            "contact_count": segment_count(db, segment.business_id, rules),
            **extra}


def _manage_segments(ctx, args):
    business_id = _bid(ctx)
    action = _enum(args, "action", {"create", "update", "delete",
                                    "preview"}, required=True)
    if action == "preview":
        rules = _validate_segment_rules(ctx.db, business_id,
                                        args.get("rules") or {})
        from .routers.contacts import segment_count
        return {"business_id": business_id, "rules": rules,
                "contact_count": segment_count(ctx.db, business_id, rules)}
    segment = None
    segment_id = _str(args, "segment_id", 64)
    if segment_id:
        segment = ctx.db.query(Segment).filter_by(
            id=segment_id, business_id=business_id).first()
        if not segment:
            raise _not_found("Segment")
    if action == "create":
        name = _str(args, "name", 160, required=True)
        rules = _validate_segment_rules(ctx.db, business_id,
                                        args.get("rules") or {})
        clash = (ctx.db.query(Segment).filter_by(business_id=business_id)
                 .filter(func.lower(Segment.name) == name.lower()).first())
        if clash:
            raise HTTPException(409, "Segment already exists")
        segment = Segment(business_id=business_id, name=name,
                          rules=json.dumps(rules))
        ctx.db.add(segment); ctx.db.flush()
        audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
              action="segment.create", entity_type="segment",
              entity_id=segment.id, details={"via": ctx.source})
        return _segment_out(ctx.db, segment, created=True)
    if segment is None:
        raise _bad("segment_id is required")
    if action == "update":
        if args.get("name"):
            name = _str(args, "name", 160)
            clash = (ctx.db.query(Segment)
                     .filter_by(business_id=business_id)
                     .filter(func.lower(Segment.name) == name.lower(),
                             Segment.id != segment.id).first())
            if clash:
                raise HTTPException(409, "Segment already exists")
            segment.name = name
        if args.get("rules") is not None:
            segment.rules = json.dumps(_validate_segment_rules(
                ctx.db, business_id, args["rules"]))
        ctx.db.flush()
        audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
              action="segment.update", entity_type="segment",
              entity_id=segment.id, details={"via": ctx.source})
        return _segment_out(ctx.db, segment, updated=True)
    ctx.db.delete(segment); ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="segment.delete", entity_type="segment",
          entity_id=segment_id, details={"via": ctx.source})
    return {"ok": True, "deleted": True, "segment_id": segment_id,
            "business_id": business_id}


def _manage_segments_preview(ctx, args):
    business_id = _bid(ctx)
    action = _enum(args, "action", {"create", "update", "delete",
                                    "preview"}, required=True)
    out = {"business_id": business_id, "action": action}
    if args.get("rules") is not None:
        rules = _validate_segment_rules(ctx.db, business_id, args["rules"])
        from .routers.contacts import segment_count
        out["contact_count"] = segment_count(ctx.db, business_id, rules)
    return out


def _upsert_company_parse(ctx, args):
    from .routers.contacts import (CompanyIn, check_owner,
                                   find_company_duplicate,
                                   normalize_domain)
    business_id = _bid(ctx)
    data = {k: v for k, v in args.items() if k in _COMPANY_FIELDS}
    company_id = _str(args, "company_id", 64)
    comp = None
    if company_id:
        comp = ctx.db.query(Company).filter_by(
            id=company_id, business_id=business_id).filter(
            Company.deleted_at.is_(None)).first()
        if not comp:
            raise _not_found("Company")
        # Patch semantics: validate provided fields via CompanyIn with
        # the current name filling the required slot.
        body = _parse(CompanyIn, {"name": comp.name, **data})
        data = body.model_dump(exclude_unset=True)
        if "name" not in args:
            data.pop("name", None)
    else:
        body = _parse(CompanyIn, data)
        data = body.model_dump(exclude_unset=True)
        data.setdefault("name", body.name)
    check_owner(ctx.db, business_id, data.get("owner_user_id"))
    if data.get("website"):
        data["website"] = data["website"].strip() or None
    if "domain" in data or "website" in data:
        domain = normalize_domain(data.get("domain"))
        if not domain and data.get("website") and "." in data["website"]:
            domain = normalize_domain(data["website"])
        data["domain"] = domain
    if comp is None:
        comp = find_company_duplicate(ctx.db, business_id, data["name"],
                                      data.get("domain"))
    return business_id, comp, data


def _upsert_company_preview(ctx, args):
    business_id, comp, data = _upsert_company_parse(ctx, args)
    return {"business_id": business_id,
            "action": "update" if comp else "create",
            "company_id": comp.id if comp else None,
            "fields": sorted(data.keys())}


def _upsert_company(ctx, args):
    from .routers.contacts import event
    business_id, comp, data = _upsert_company_parse(ctx, args)
    created = comp is None
    if created:
        comp = Company(business_id=business_id, **data)
        ctx.db.add(comp); ctx.db.flush()
        event(ctx.db, business_id, None, _actor(ctx), "company_created",
              f"Company created: {comp.name}", company_id=comp.id)
    else:
        for key, value in data.items():
            setattr(comp, key, value)
        ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="company.create" if created else "company.update",
          entity_type="company", entity_id=comp.id,
          details={"via": ctx.source})
    ctx.db.flush()
    return _company_out(ctx.db, comp, created=created,
                        updated=not created)


def _add_note(ctx, args):
    from .routers.contacts import NoteIn, event, get_cb
    business_id = _bid(ctx)
    cb = get_cb(ctx.db, business_id,
                _str(args, "contact_business_id", 64, required=True))
    body = _parse(NoteIn, {"body": args.get("body"),
                           "pinned": args.get("pinned", False)})
    note = Note(business_id=business_id, contact_business_id=cb.id,
                author_user_id=_actor(ctx), body=body.body,
                pinned=body.pinned)
    ctx.db.add(note)
    event(ctx.db, business_id, cb.id, _actor(ctx), "note_added",
          "Note added")
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="contact.note", entity_type="contact", entity_id=cb.id,
          details={"via": ctx.source, "pinned": body.pinned})
    ctx.db.flush()
    return {"id": note.id, "business_id": business_id,
            "contact_business_id": cb.id, "pinned": note.pinned,
            "created_at": note.created_at.isoformat()
            if note.created_at else None}


def _add_note_preview(ctx, args):
    from .routers.contacts import NoteIn, get_cb
    business_id = _bid(ctx)
    cb = get_cb(ctx.db, business_id,
                _str(args, "contact_business_id", 64, required=True))
    _parse(NoteIn, {"body": args.get("body"),
                    "pinned": args.get("pinned", False)})
    return {"business_id": business_id, "contact_business_id": cb.id,
            "pinned": bool(args.get("pinned"))}


def _merge_parse(ctx, args):
    from .routers.contacts import get_cb
    business_id = _bid(ctx)
    source_id = _str(args, "source_id", 64) or _str(
        args, "source_contact_business_id", 64, required=True)
    target_id = _str(args, "target_id", 64) or _str(
        args, "target_contact_business_id", 64, required=True)
    if source_id == target_id:
        raise _bad("Cannot merge a contact into itself")
    return (business_id, get_cb(ctx.db, business_id, source_id),
            get_cb(ctx.db, business_id, target_id))


def _merge_preview(ctx, args):
    business_id, src, tgt = _merge_parse(ctx, args)
    return {"business_id": business_id, "source_id": src.id,
            "target_id": tgt.id,
            "moves": _contact_links(ctx.db, business_id, src.id),
            "source_soft_deleted": True}


def _merge_contacts(ctx, args):
    from .routers.contacts import event
    business_id, src, tgt = _merge_parse(ctx, args)
    moved = _contact_links(ctx.db, business_id, src.id)
    for key in PERSON_FIELDS:
        if not getattr(tgt.contact, key) and getattr(src.contact, key) \
                and key != "email":
            setattr(tgt.contact, key, getattr(src.contact, key))
    for key in ("company_id", "company_role", "owner_user_id", "source",
                "external_id", "external_source"):
        if not getattr(tgt, key) and getattr(src, key):
            setattr(tgt, key, getattr(src, key))
    tgt.lead_score = max(tgt.lead_score, src.lead_score)
    # Memberships/custom values: move, dropping duplicates.
    for model, key in ((ContactTag, "tag_id"),
                       (ContactListMember, "list_id"),
                       (CustomFieldValue, "custom_field_id")):
        for row in ctx.db.query(model).filter_by(
                contact_business_id=src.id).all():
            clash = ctx.db.query(model).filter_by(
                contact_business_id=tgt.id,
                **{key: getattr(row, key)}).first()
            if clash:
                ctx.db.delete(row)
            else:
                row.contact_business_id = tgt.id
    # Records that point at the contact follow it to the target.
    for model in (Note, TimelineEvent, Deal, Subscription, Invoice,
                  Conversation):
        ctx.db.query(model).filter_by(
            business_id=business_id, contact_business_id=src.id).update(
            {"contact_business_id": tgt.id}, synchronize_session=False)
    src.deleted_at = _now()
    ctx.db.flush()
    event(ctx.db, business_id, tgt.id, _actor(ctx), "contact_merged",
          "Duplicate contact merged into this contact",
          {"source_id": src.id})
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="contact.merge", entity_type="contact", entity_id=tgt.id,
          details={"via": ctx.source, "source_id": src.id})
    ctx.db.flush()
    return _contact_out(ctx.db, tgt, merged=True, source_id=src.id,
                        moved=moved)


# ================================================================ deals
def _resolve_pipeline(ctx, business_id, args, required=False):
    from .routers.deals import get_pipeline
    pipeline_id = _str(args, "pipeline_id", 64)
    if pipeline_id:
        return get_pipeline(ctx.db, business_id, pipeline_id)
    name = _str(args, "pipeline_name", 200)
    q = ctx.db.query(Pipeline).filter_by(business_id=business_id).filter(
        Pipeline.deleted_at.is_(None), Pipeline.status == "active")
    if name:
        pipe = q.filter(func.lower(Pipeline.name)
                        == name.lower()).first()
        if not pipe:
            raise _not_found("Pipeline")
        return pipe
    if required:
        raise _bad("pipeline_id or pipeline_name is required")
    pipe = q.order_by(Pipeline.is_default.desc(), Pipeline.sort_order,
                      Pipeline.created_at).first()
    if not pipe:
        raise _bad("No pipeline exists in this business")
    return pipe


def _resolve_stage(ctx, business_id, pipeline, args, required=False):
    from .routers.deals import get_stage
    stage_id = _str(args, "stage_id", 64)
    if stage_id:
        return get_stage(ctx.db, business_id, pipeline.id, stage_id)
    name = _str(args, "stage_name", 160)
    if name:
        stage = next((s for s in pipeline.stages
                      if s.name.lower() == name.lower()), None)
        if not stage:
            raise _bad("Stage not found in this pipeline")
        return stage
    if required:
        raise _bad("stage_id or stage_name is required")
    stages = sorted(pipeline.stages, key=lambda s: s.sort_order)
    if not stages:
        raise _bad("Pipeline has no stages")
    return stages[0]


def _get_deal(ctx, business_id, args):
    from .routers.deals import get_deal
    return get_deal(ctx.db, business_id,
                    _str(args, "deal_id", 64, required=True))


def _create_deal_parse(ctx, args):
    from .routers.deals import DealIn
    business_id = _bid(ctx)
    pipeline = _resolve_pipeline(ctx, business_id, args)
    stage = _resolve_stage(ctx, business_id, pipeline, args)
    if stage.is_lost:
        raise _bad("Create the deal in an open stage, then mark it "
                   "lost with a reason (crm_mark_deal_lost)")
    data = {k: v for k, v in args.items() if k in _DEAL_FIELDS}
    body = _parse(DealIn, {**data, "pipeline_id": pipeline.id,
                           "stage_id": stage.id})
    # Won-deal payment parity with REST DealIn: payment_* applies only
    # when created into a Won stage; a paid/partial status on an open
    # stage is a 422 exactly like REST create_deal.
    payment = _payment_args(args)
    if payment and not stage.is_won and payment["status"] != "unpaid":
        raise _bad("payment_status can only be set on a won deal")
    return business_id, pipeline, stage, body, payment


def _create_deal_preview(ctx, args):
    import uuid as _uuid
    from .routers.contacts import check_company, check_owner, get_cb
    from .routers.deals import build_line_items
    business_id, pipeline, stage, body, payment = \
        _create_deal_parse(ctx, args)
    if body.contact_business_id:
        get_cb(ctx.db, business_id, body.contact_business_id)
    check_company(ctx.db, business_id, body.company_id)
    check_owner(ctx.db, business_id, body.owner_user_id)
    items = build_line_items(ctx.db, business_id, body.currency,
                             body.line_items)
    out = {"business_id": business_id, "pipeline_id": pipeline.id,
           "stage_id": stage.id, "stage_name": stage.name,
           "title": body.title, "currency": body.currency,
           "line_items": len(body.line_items),
           "marks_won": bool(stage.is_won)}
    if payment and stage.is_won:
        # Transient deal (fresh id, never added) so due/paid math is
        # exact with zero already-collected money.
        transient = Deal(id=str(_uuid.uuid4()),
                         business_id=business_id, currency=body.currency)
        transient.line_items = items
        out["payment"] = _payment_preview(ctx, transient, payment)
    return out


def _create_deal(ctx, args):
    from .routers.contacts import check_company, check_owner, get_cb
    from .routers.deals import (apply_won, build_line_items,
                                record_history, set_deal_tags, timeline)
    business_id, pipeline, stage, body, payment = \
        _create_deal_parse(ctx, args)
    if body.contact_business_id:
        get_cb(ctx.db, business_id, body.contact_business_id)
    check_company(ctx.db, business_id, body.company_id)
    check_owner(ctx.db, business_id, body.owner_user_id)
    deal = Deal(business_id=business_id, pipeline_id=pipeline.id,
                stage_id=stage.id,
                contact_business_id=body.contact_business_id,
                company_id=body.company_id,
                owner_user_id=body.owner_user_id or _actor(ctx),
                title=body.title,
                description=(body.description.strip() or None)
                if body.description else None,
                currency=body.currency,
                probability=body.probability
                if body.probability is not None else stage.probability,
                expected_close_date=body.expected_close_date,
                source=body.source, next_action=body.next_action,
                next_action_date=body.next_action_date,
                stage_entered_at=_now())
    deal.line_items = build_line_items(ctx.db, business_id,
                                       body.currency, body.line_items)
    ctx.db.add(deal); ctx.db.flush()
    if body.tag_ids:
        set_deal_tags(ctx.db, business_id, deal, body.tag_ids)
    record_history(ctx.db, deal, None, stage, _actor(ctx),
                   note="Deal created")
    timeline(ctx.db, deal, _actor(ctx), "deal_created",
             f"Deal created: {deal.title} ({stage.name})")
    emit_event(ctx.db, business_id, "deal_created",
               {"contact_business_id": deal.contact_business_id,
                "deal_id": deal.id, "pipeline_id": pipeline.id,
                "stage_id": stage.id, "stage_name": stage.name},
               event_key=f"deal_created:{deal.id}", actor_id=_actor(ctx))
    payment_result = None
    if stage.is_won:
        apply_won(ctx.db, deal, _actor(ctx))
        if payment:
            payment_result = _apply_payment(ctx, deal, payment)
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="deal.create", entity_type="deal", entity_id=deal.id,
          details={"via": ctx.source})
    ctx.db.flush()
    return _deal_out(ctx.db, deal, created=True,
                     payment=payment_result)


def _update_deal_parse(ctx, args):
    from .routers.deals import DealPatch
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    data = {k: v for k, v in args.items() if k in _DEAL_FIELDS}
    body = _parse(DealPatch, data)
    return business_id, deal, body.model_dump(exclude_unset=True)


def _update_deal_preview(ctx, args):
    business_id, deal, data = _update_deal_parse(ctx, args)
    return {"business_id": business_id, "deal_id": deal.id,
            "fields": sorted(data.keys())}


def _update_deal(ctx, args):
    from .routers.contacts import check_company, check_owner, get_cb
    from .routers.deals import (LineItemIn, build_line_items,
                                set_deal_tags, timeline)
    business_id, deal, data = _update_deal_parse(ctx, args)
    if data.get("contact_business_id"):
        get_cb(ctx.db, business_id, data["contact_business_id"])
    if "company_id" in data:
        check_company(ctx.db, business_id, data["company_id"])
    if data.get("owner_user_id"):
        check_owner(ctx.db, business_id, data["owner_user_id"])
    tag_ids = data.pop("tag_ids", None)
    line_items = data.pop("line_items", None)
    for key, value in data.items():
        setattr(deal, key, value)
    if line_items is not None:
        deal.line_items = build_line_items(
            ctx.db, business_id, deal.currency,
            [LineItemIn(**li) for li in line_items])
    if tag_ids is not None:
        set_deal_tags(ctx.db, business_id, deal, tag_ids)
    timeline(ctx.db, deal, _actor(ctx), "deal_updated",
             f"Deal updated: {deal.title}")
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="deal.update", entity_type="deal", entity_id=deal.id,
          details={"via": ctx.source, "fields": sorted(data.keys())})
    ctx.db.flush()
    return _deal_out(ctx.db, deal, updated=True)


def _payment_args(args, required=False):
    """Won-deal payment payload (same fields as REST move/payment-status):
    payment_status unpaid|partial|paid (+ partially_paid alias),
    payment_amount_minor = TOTAL paid toward the deal (required for
    partial, defaults to amount due for paid), payment_paid_at ISO,
    payment_method bank|cash|card|other. Returns None when absent
    (unless required); amount/date/method without a status is invalid,
    exactly like REST _apply_payment_payload."""
    from .deal_payments import (DealPaymentError, normalize_method,
                                normalize_status)
    status_raw = _str(args, "payment_status", 30)
    amount = args.get("payment_amount_minor")
    paid_at_raw = _str(args, "payment_paid_at", 64)
    method_raw = _str(args, "payment_method", 30)
    if not status_raw:
        if amount is not None or paid_at_raw or method_raw:
            raise _bad("payment_status is required with payment "
                       "amount/date/method")
        if required:
            raise _bad("payment_status is required")
        return None
    try:
        status = normalize_status(status_raw)
        method = normalize_method(method_raw)
    except DealPaymentError as exc:
        raise _bad(str(exc)) from exc
    if amount is not None and (isinstance(amount, bool)
                               or not isinstance(amount, int)
                               or amount < 0 or amount > 10**12):
        raise _bad("payment_amount_minor must be an integer between "
                   "0 and 1000000000000 (minor units, never a float)")
    if status == "partial" and not amount:
        raise _bad("Partially paid requires payment_amount_minor")
    paid_at = None
    if paid_at_raw:
        try:
            paid_at = datetime.fromisoformat(
                paid_at_raw.replace("Z", "+00:00"))
        except ValueError:
            raise _bad("payment_paid_at must be an ISO date/datetime")
    return {"status": status, "amount_minor": amount,
            "paid_at": paid_at, "method": method}


def _payment_preview(ctx, deal, payment):
    """Exact payment outcome for confirm previews (no writes): amount
    due, target total paid, outstanding after. Validates the cases
    set_deal_payment would reject so a token is never issued for them."""
    from .deal_payments import due_minor, paid_minor
    due = due_minor(deal)
    if payment["status"] == "paid" and payment["amount_minor"] == 0 \
            and due > 0:
        raise _bad("payment_amount_minor must be greater than 0")
    target = {"unpaid": 0,
              "partial": payment["amount_minor"] or 0,
              "paid": payment["amount_minor"]
              if payment["amount_minor"] is not None else due,
              }[payment["status"]]
    # Invoice/manual money already collected cannot be un-collected;
    # set_deal_payment only tops up the difference.
    already = paid_minor(ctx.db, deal)
    effective = max(already, target)
    return {
        "payment_status": payment["status"],
        "payment_method": payment["method"],
        "payment_paid_at": payment["paid_at"].isoformat()
        if payment["paid_at"] else None,
        "amount_due_minor": due,
        "amount_paid_minor": effective,
        "amount_outstanding_minor": max(0, due - effective),
        "currency": deal.currency,
        "note": "Paid/partial creates a real succeeded Payment "
                "(source='deal') so collected revenue moves; recurring "
                "lines start an active won_deal subscription (MRR). "
                "Unpaid voids the deal payment and cancels those "
                "subscriptions. Invoice payments count toward the "
                "total and are never double-counted.",
    }


def _apply_payment(ctx, deal, payment):
    from .deal_payments import DealPaymentError, set_deal_payment
    try:
        return set_deal_payment(ctx.db, deal, _actor(ctx),
                                payment["status"],
                                amount_minor=payment["amount_minor"],
                                paid_at=payment["paid_at"],
                                method=payment["method"])
    except DealPaymentError as exc:
        raise _bad(str(exc)) from exc


def _reverse_payment_if_any(ctx, deal, reason):
    """Leaving Won (move to open stage / lost / delete) reverses the
    won-deal payment like REST: void source='deal' payments, cancel
    won_deal subscriptions, reset to unpaid. Also cleans up a stale
    paid status on a non-won deal. No-op when nothing was paid."""
    if deal.status == "won" or \
            (getattr(deal, "payment_status", None) or "unpaid") != "unpaid":
        from .deal_payments import reverse_deal_payment
        return reverse_deal_payment(ctx.db, deal, _actor(ctx),
                                    reason=reason)
    return None


def _move_deal_parse(ctx, args):
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    pipeline = ctx.db.get(Pipeline, deal.pipeline_id)
    target = _resolve_stage(ctx, business_id, pipeline, args,
                            required=True)
    if target.is_won:
        raise _bad("Use crm_mark_deal_won to move a deal to a Won "
                   "stage (confirm tier)")
    if target.is_lost:
        raise _bad("Use crm_mark_deal_lost to move a deal to a Lost "
                   "stage (exit reason + confirm tier)")
    current = ctx.db.get(PipelineStage, deal.stage_id)
    return business_id, deal, current, target


def _move_deal_preview(ctx, args):
    business_id, deal, current, target = _move_deal_parse(ctx, args)
    return {"business_id": business_id, "deal_id": deal.id,
            "from_stage": current.name if current else None,
            "to_stage": target.name, "already_there":
                target.id == deal.stage_id,
            "reverses_payment": target.id != deal.stage_id and (
                deal.status == "won" or
                (deal.payment_status or "unpaid") != "unpaid"),
            "payment_status": deal.payment_status or "unpaid"}


def _move_deal(ctx, args):
    from .routers.deals import record_history, timeline
    business_id, deal, current, target = _move_deal_parse(ctx, args)
    if target.id == deal.stage_id:
        return _deal_out(ctx.db, deal, moved=False)
    record_history(ctx.db, deal, current, target, _actor(ctx),
                   note=_str(args, "note", 500))
    # Moving out of Won reverses the won-deal payment (REST parity).
    payment_reversal = _reverse_payment_if_any(
        ctx, deal, reason="Deal moved out of Won")
    deal.stage_id = target.id
    deal.stage_entered_at = _now()
    deal.probability = target.probability
    if deal.status in ("won", "lost", "disqualified", "archived"):
        deal.status = "open"; deal.won_at = None
    timeline(ctx.db, deal, _actor(ctx), "deal_stage_changed",
             f"Deal moved: {deal.title} → {target.name}")
    emit_event(ctx.db, business_id, "deal_stage_changed",
               {"contact_business_id": deal.contact_business_id,
                "deal_id": deal.id, "pipeline_id": deal.pipeline_id,
                "stage_id": target.id, "stage_name": target.name,
                "from_stage_id": current.id if current else None,
                "to_stage_id": target.id},
               event_key=f"deal_stage:{deal.id}:"
                         f"{current.id if current else '-'}->"
                         f"{target.id}:{_now().isoformat()}",
               actor_id=_actor(ctx))
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="deal.move", entity_type="deal", entity_id=deal.id,
          details={"via": ctx.source, "to_stage_id": target.id})
    ctx.db.flush()
    return _deal_out(ctx.db, deal, moved=True,
                     payment_reversal=payment_reversal)


def _won_stage(ctx, deal):
    pipeline = ctx.db.get(Pipeline, deal.pipeline_id)
    stages = sorted(pipeline.stages, key=lambda s: s.sort_order) \
        if pipeline else []
    return next((s for s in stages if s.is_won), None)


def _mark_won_preview(ctx, args):
    from .routers.deals import line_totals
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    payment = _payment_args(args)
    stage = _won_stage(ctx, deal)
    if not stage:
        raise _bad("Pipeline has no Won stage")
    items = list(deal.line_items)
    recurring = [i for i in items
                 if i.interval in ("monthly", "yearly")]
    paid = payment and payment["status"] in ("partial", "paid")
    return {"business_id": business_id, "deal_id": deal.id,
            "title": deal.title, "already_won": deal.status == "won",
            "won_stage": stage.name, "currency": deal.currency,
            "totals": line_totals(items),
            "payment": _payment_preview(ctx, deal, payment)
            if payment else None,
            "subscription": ("active" if paid else "pending_setup")
            if recurring else None,
            "project": "pending_setup",
            "note": "Without payment_status the won deal stays unpaid "
                    "(subscription/project pending_setup). With "
                    "payment_status paid/partial a real Payment is "
                    "recorded and recurring lines start an active "
                    "won_deal subscription; project creation stays an "
                    "explicit project step."}


def _mark_won(ctx, args):
    from .routers.deals import apply_won, record_history, timeline
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    payment = _payment_args(args)
    if deal.status == "won":
        # Already won: a payment payload still applies (same service
        # as crm_set_deal_payment_status); without one it is a no-op.
        result = _apply_payment(ctx, deal, payment) if payment else None
        ctx.db.flush()
        return _deal_out(ctx.db, deal, already_won=True, payment=result)
    stage = _won_stage(ctx, deal)
    if not stage:
        raise _bad("Pipeline has no Won stage")
    current = ctx.db.get(PipelineStage, deal.stage_id)
    if stage.id != deal.stage_id:
        record_history(ctx.db, deal, current, stage, _actor(ctx),
                       note="Deal won")
        deal.stage_id = stage.id
        deal.stage_entered_at = _now()
        timeline(ctx.db, deal, _actor(ctx), "deal_stage_changed",
                 f"Deal moved: {deal.title} → {stage.name}")
        emit_event(ctx.db, business_id, "deal_stage_changed",
                   {"contact_business_id": deal.contact_business_id,
                    "deal_id": deal.id, "pipeline_id": deal.pipeline_id,
                    "stage_id": stage.id, "stage_name": stage.name,
                    "from_stage_id": current.id if current else None,
                    "to_stage_id": stage.id},
                   event_key=f"deal_stage:{deal.id}:"
                             f"{current.id if current else '-'}->"
                             f"{stage.id}:{_now().isoformat()}",
                   actor_id=_actor(ctx))
    apply_won(ctx.db, deal, _actor(ctx),
              _str(args, "won_reason", 500))
    result = _apply_payment(ctx, deal, payment) if payment else None
    ctx.db.flush()
    return _deal_out(ctx.db, deal, won=True, payment=result)


def _set_payment_parse(ctx, args):
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    payment = _payment_args(args, required=True)
    if deal.status != "won":
        raise _bad("Only a won deal can have a payment status; "
                   "move it to Won first (crm_mark_deal_won)")
    return business_id, deal, payment


def _set_payment_preview(ctx, args):
    business_id, deal, payment = _set_payment_parse(ctx, args)
    return {"business_id": business_id, "deal_id": deal.id,
            "title": deal.title,
            "current_payment_status": deal.payment_status or "unpaid",
            **_payment_preview(ctx, deal, payment)}


def _set_payment(ctx, args):
    business_id, deal, payment = _set_payment_parse(ctx, args)
    result = _apply_payment(ctx, deal, payment)
    ctx.db.flush()
    return _deal_out(ctx.db, deal, payment=result)


def _exit_payload(ctx, args, exit_type):
    from .routers.deals import ExitIn
    data = {k: args[k] for k in ("reason_id", "category", "note",
                                 "competitor", "follow_up_date")
            if k in args}
    return _parse(ExitIn, {**data, "exit_type": exit_type})


def _mark_lost_parse(ctx, args):
    from .routers.deals import resolve_exit_reason
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    exit_type = _enum(args, "exit_type",
                      {"lost", "disqualified", "archived"}, "lost")
    payload = _exit_payload(ctx, args, exit_type)
    reason, category = resolve_exit_reason(ctx.db, business_id, payload)
    return business_id, deal, payload, reason, category


def _mark_lost_preview(ctx, args):
    business_id, deal, payload, reason, category = \
        _mark_lost_parse(ctx, args)
    return {"business_id": business_id, "deal_id": deal.id,
            "title": deal.title, "exit_type": payload.exit_type,
            "reason": reason.name if reason else category,
            "category": category,
            "competitor": payload.competitor,
            "reverses_payment": deal.status == "won" or
            (deal.payment_status or "unpaid") != "unpaid",
            "payment_status": deal.payment_status or "unpaid",
            "already_closed": deal.status in
            ("lost", "disqualified", "archived")}


def _mark_lost(ctx, args):
    from .routers.deals import apply_exit, record_history, timeline
    business_id, deal, payload, reason, category = \
        _mark_lost_parse(ctx, args)
    pipeline = ctx.db.get(Pipeline, deal.pipeline_id)
    stages = sorted(pipeline.stages, key=lambda s: s.sort_order) \
        if pipeline else []
    lost_stage = next((s for s in stages if s.is_lost), None)
    current = ctx.db.get(PipelineStage, deal.stage_id)
    if lost_stage and lost_stage.id != deal.stage_id:
        record_history(ctx.db, deal, current, lost_stage, _actor(ctx),
                       note=f"Deal {payload.exit_type}")
        deal.stage_id = lost_stage.id
        deal.stage_entered_at = _now()
        deal.probability = lost_stage.probability
        timeline(ctx.db, deal, _actor(ctx), "deal_stage_changed",
                 f"Deal moved: {deal.title} → {lost_stage.name}")
    # Leaving Won reverses the won-deal payment (apply_exit also does
    # this for won deals; doing it here covers a stale paid status on
    # a non-won deal, and the second reversal is a no-op).
    payment_reversal = _reverse_payment_if_any(
        ctx, deal, reason=f"Deal {payload.exit_type}")
    apply_exit(ctx.db, deal, payload, _actor(ctx), from_stage=current)
    ctx.db.flush()
    return _deal_out(ctx.db, deal, closed=True,
                     payment_reversal=payment_reversal)


def _delete_deal_parse(ctx, args):
    from .routers.deals import resolve_exit_reason
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    payload = _exit_payload(ctx, args, "deleted")
    reason, category = resolve_exit_reason(ctx.db, business_id, payload)
    return business_id, deal, payload, reason, category


def _delete_deal_preview(ctx, args):
    business_id, deal, payload, reason, category = \
        _delete_deal_parse(ctx, args)
    return {"business_id": business_id, "deal_id": deal.id,
            "title": deal.title, "soft_delete": True,
            "reason": reason.name if reason else category,
            "category": category,
            "reverses_payment": deal.status == "won" or
            (deal.payment_status or "unpaid") != "unpaid",
            "payment_status": deal.payment_status or "unpaid",
            "line_items": len(list(deal.line_items)),
            "subscriptions": ctx.db.query(func.count(Subscription.id))
            .filter_by(business_id=business_id, deal_id=deal.id)
            .scalar() or 0,
            "invoices": ctx.db.query(func.count(Invoice.id))
            .filter_by(business_id=business_id, deal_id=deal.id)
            .scalar() or 0}


def _delete_deal(ctx, args):
    from .routers.deals import apply_exit
    business_id, deal, payload, reason, category = \
        _delete_deal_parse(ctx, args)
    payment_reversal = _reverse_payment_if_any(
        ctx, deal, reason="Deal deleted")
    apply_exit(ctx.db, deal, payload, _actor(ctx))
    ctx.db.flush()
    return {"ok": True, "deal_id": deal.id, "soft_deleted": True,
            "business_id": business_id,
            "payment_reversal": payment_reversal}


def _pipeline_actions_parse(ctx, args):
    business_id = _bid(ctx)
    action = _enum(args, "action",
                   {"create_pipeline", "update_pipeline",
                    "archive_pipeline", "create_stage", "update_stage",
                    "reorder_stages", "delete_stage"}, required=True)
    pipeline = None
    if action != "create_pipeline":
        pipeline = _resolve_pipeline(ctx, business_id, args,
                                     required=True)
    return business_id, action, pipeline


def _manage_stages_preview(ctx, args):
    business_id, action, pipeline = _pipeline_actions_parse(ctx, args)
    out = {"business_id": business_id, "action": action,
           "pipeline_id": pipeline.id if pipeline else None,
           "pipeline_name": pipeline.name if pipeline else
           _str(args, "name", 200)}
    if action == "delete_stage":
        stage = _resolve_stage(ctx, business_id, pipeline, args,
                               required=True)
        deals = ctx.db.query(func.count(Deal.id)).filter_by(
            stage_id=stage.id).filter(
            Deal.deleted_at.is_(None)).scalar() or 0
        out.update(stage_id=stage.id, stage_name=stage.name,
                   deals_in_stage=deals,
                   move_to_stage_id=_str(args, "move_to_stage_id", 64))
        if deals and not out["move_to_stage_id"]:
            raise _bad(f"Stage has {deals} deals; provide "
                       f"move_to_stage_id")
    if action == "archive_pipeline":
        out["open_deals"] = ctx.db.query(func.count(Deal.id)).filter_by(
            pipeline_id=pipeline.id, status="open").filter(
            Deal.deleted_at.is_(None)).scalar() or 0
    if action == "reorder_stages":
        out["stage_ids"] = _str_list(args, "stage_ids", 100)
    return out


def _manage_stages(ctx, args):
    from .routers.deals import (PipelineIn, PipelinePatch, StageIn,
                                StagePatch, apply_won, get_stage,
                                record_history, serialize_pipeline,
                                serialize_stage)
    business_id, action, pipeline = _pipeline_actions_parse(ctx, args)
    db = ctx.db
    if action == "create_pipeline":
        stages_in = args.get("stages") or []
        if not isinstance(stages_in, list) or len(stages_in) > 50:
            raise _bad("stages must be a list of at most 50")
        body = _parse(PipelineIn, {
            "name": _str(args, "name", 200, required=True),
            "description": _str(args, "description", 2000),
            "is_default": bool(args.get("is_default")),
            "stages": stages_in})
        stages = body.stages or [
            StageIn(name="New Lead", color="#9CA3AF", probability=10),
            StageIn(name="Won", color="#00B14F", probability=100,
                    is_won=True),
            StageIn(name="Lost", color="#DC2626", probability=0,
                    is_lost=True)]
        if body.is_default:
            db.query(Pipeline).filter_by(
                business_id=business_id).update({"is_default": False})
        pipeline = Pipeline(business_id=business_id, name=body.name,
                            description=body.description,
                            is_default=body.is_default)
        db.add(pipeline); db.flush()
        for idx, stage_in in enumerate(stages):
            db.add(PipelineStage(business_id=business_id,
                                 pipeline_id=pipeline.id, sort_order=idx,
                                 **stage_in.model_dump()))
        audit(db, business_id=business_id, actor_id=_actor(ctx),
              action="pipeline.created", entity_type="pipeline",
              entity_id=pipeline.id, details={"via": ctx.source})
        db.flush()
        return {**serialize_pipeline(db, pipeline), "created": True}
    if action == "update_pipeline":
        body = _parse(PipelinePatch, {
            k: args[k] for k in ("name", "description", "is_default",
                                 "status") if k in args})
        data = body.model_dump(exclude_unset=True)
        if data.get("is_default"):
            db.query(Pipeline).filter_by(
                business_id=business_id).update({"is_default": False})
        for key, value in data.items():
            setattr(pipeline, key, value)
        audit(db, business_id=business_id, actor_id=_actor(ctx),
              action="pipeline.updated", entity_type="pipeline",
              entity_id=pipeline.id, details={"via": ctx.source})
        db.flush()
        return {**serialize_pipeline(db, pipeline), "updated": True}
    if action == "archive_pipeline":
        open_deals = db.query(func.count(Deal.id)).filter_by(
            pipeline_id=pipeline.id, status="open").filter(
            Deal.deleted_at.is_(None)).scalar() or 0
        if open_deals:
            raise HTTPException(
                409, f"Pipeline has {open_deals} open deals; move deals "
                     f"first")
        pipeline.status = "archived"; pipeline.deleted_at = _now()
        audit(db, business_id=business_id, actor_id=_actor(ctx),
              action="pipeline.archived", entity_type="pipeline",
              entity_id=pipeline.id, details={"via": ctx.source})
        db.flush()
        return {"ok": True, "pipeline_id": pipeline.id,
                "archived": True, "business_id": business_id}
    if action == "create_stage":
        body = _parse(StageIn, {
            k: args[k] for k in ("name", "color", "probability",
                                 "is_won", "is_lost", "stale_after_days")
            if k in args})
        if body.is_won and body.is_lost:
            raise _bad("A stage cannot be both Won and Lost")
        stages = sorted(pipeline.stages, key=lambda s: s.sort_order)
        position = args.get("position")
        if position is None:
            position = len(stages)
        if isinstance(position, bool) or not isinstance(position, int) \
                or not 0 <= position <= len(stages):
            raise _bad(f"position must be an integer 0-{len(stages)}")
        for stage in stages[position:]:
            stage.sort_order += 1
        stage = PipelineStage(business_id=business_id,
                              pipeline_id=pipeline.id,
                              sort_order=position, **body.model_dump())
        db.add(stage); db.flush()
        audit(db, business_id=business_id, actor_id=_actor(ctx),
              action="pipeline.stage_created", entity_type="pipeline",
              entity_id=pipeline.id, details={"via": ctx.source,
                                              "stage": stage.name})
        return {**serialize_stage(db, stage), "created": True}
    if action == "update_stage":
        stage = _resolve_stage(ctx, business_id, pipeline, args,
                               required=True)
        body = _parse(StagePatch, {
            k: args[k] for k in ("name", "color", "probability",
                                 "is_won", "is_lost", "stale_after_days")
            if k in args})
        data = body.model_dump(exclude_unset=True)
        if data.get("is_won", stage.is_won) and \
                data.get("is_lost", stage.is_lost):
            raise _bad("A stage cannot be both Won and Lost")
        for key, value in data.items():
            setattr(stage, key, value)
        audit(db, business_id=business_id, actor_id=_actor(ctx),
              action="pipeline.stage_updated", entity_type="pipeline",
              entity_id=pipeline.id, details={"via": ctx.source,
                                              "stage": stage.name})
        db.flush()
        return {**serialize_stage(db, stage), "updated": True}
    if action == "reorder_stages":
        stage_ids = _str_list(args, "stage_ids", 100)
        stages = {s.id: s for s in pipeline.stages}
        if set(stage_ids) != set(stages) or \
                len(stage_ids) != len(stages):
            raise _bad("stage_ids must contain exactly this pipeline's "
                       "stages")
        for idx, stage_id in enumerate(stage_ids):
            stages[stage_id].sort_order = idx
        audit(db, business_id=business_id, actor_id=_actor(ctx),
              action="pipeline.stages_reordered",
              entity_type="pipeline", entity_id=pipeline.id,
              details={"via": ctx.source})
        db.flush()
        return {**serialize_pipeline(db, pipeline), "reordered": True}
    # delete_stage
    stage = _resolve_stage(ctx, business_id, pipeline, args,
                           required=True)
    if len(pipeline.stages) <= 1:
        raise HTTPException(409, "Cannot delete the only stage in a "
                                 "pipeline")
    deals = db.query(Deal).filter_by(stage_id=stage.id).filter(
        Deal.deleted_at.is_(None)).all()
    move_to = _str(args, "move_to_stage_id", 64)
    if deals and not move_to:
        raise HTTPException(409, f"Stage has {len(deals)} deals; "
                                 f"provide move_to_stage_id")
    if deals:
        target = get_stage(db, business_id, pipeline.id, move_to)
        if target.id == stage.id:
            raise _bad("move_to_stage_id must be a different stage")
        if target.is_lost:
            raise _bad("Deals cannot be bulk-moved into a Lost stage "
                       "(exit reason required per deal)")
        for deal in deals:
            record_history(db, deal, stage, target, _actor(ctx),
                           note="Stage deleted; deal moved")
            if not target.is_won:
                # Bulk move out of Won reverses won-deal payments
                # (REST delete_stage parity).
                _reverse_payment_if_any(
                    ctx, deal, reason="Deal moved out of Won")
                if deal.status == "won":
                    deal.status = "open"; deal.won_at = None
            deal.stage_id = target.id
            deal.stage_entered_at = _now()
            if target.is_won and deal.status == "open":
                apply_won(db, deal, _actor(ctx))
    stage_name = stage.name
    db.delete(stage)
    audit(db, business_id=business_id, actor_id=_actor(ctx),
          action="pipeline.stage_deleted", entity_type="pipeline",
          entity_id=pipeline.id,
          details={"via": ctx.source, "stage": stage_name,
                   "moved": len(deals)})
    db.flush()
    return {"ok": True, "deleted_stage": stage_name,
            "moved_deals": len(deals), "business_id": business_id,
            "pipeline_id": pipeline.id}


def _line_items_parse(ctx, args):
    business_id = _bid(ctx)
    deal = _get_deal(ctx, business_id, args)
    action = _enum(args, "action", {"add", "remove", "replace",
                                    "update"}, required=True)
    if deal.status != "open":
        raise _bad("Line items can only change on an open deal")
    return business_id, deal, action


def _line_items_preview(ctx, args):
    business_id, deal, action = _line_items_parse(ctx, args)
    return {"business_id": business_id, "deal_id": deal.id,
            "action": action,
            "current_items": len(list(deal.line_items)),
            "currency": deal.currency}


def _deal_line_items(ctx, args):
    from .routers.deals import (LineItemIn, build_line_items,
                                line_totals, serialize_line, timeline)
    business_id, deal, action = _line_items_parse(ctx, args)
    db = ctx.db
    if action in ("add", "replace"):
        raw = args.get("line_items")
        if not isinstance(raw, list) or not raw or len(raw) > 100:
            raise _bad("line_items must be a list of 1-100 items")
        inputs = [_parse(LineItemIn, item, "line item")
                  if isinstance(item, dict) else
                  (_ for _ in ()).throw(_bad("line item must be an "
                                             "object"))
                  for item in raw]
        built = build_line_items(db, business_id, deal.currency, inputs)
        if action == "replace":
            deal.line_items = built
        else:
            offset = max([i.sort_order for i in deal.line_items],
                         default=-1) + 1
            for idx, item in enumerate(built):
                item.deal_id = deal.id
                item.sort_order = offset + idx
                db.add(item)
        db.flush()
    elif action == "remove":
        item_id = _str(args, "line_item_id", 64, required=True)
        item = db.query(DealLineItem).filter_by(
            id=item_id, deal_id=deal.id,
            business_id=business_id).first()
        if not item:
            raise _not_found("Line item")
        db.delete(item); db.flush()
    else:  # update one item in place (snapshot fields stay explicit)
        item_id = _str(args, "line_item_id", 64, required=True)
        item = db.query(DealLineItem).filter_by(
            id=item_id, deal_id=deal.id,
            business_id=business_id).first()
        if not item:
            raise _not_found("Line item")
        data = {k: args[k] for k in
                ("name", "quantity", "unit_price_minor", "interval",
                 "discount_percent", "setup_fee_minor", "trial_days")
                if k in args}
        body = _parse(LineItemIn, {"name": item.name, **data})
        for key in data:
            setattr(item, key, getattr(body, key))
        if item.interval not in ("one_time", "monthly", "yearly",
                                 "hourly", "usage"):
            raise _bad("Invalid line item interval")
        db.flush()
    timeline(db, deal, _actor(ctx), "deal_updated",
             f"Deal line items updated: {deal.title}")
    audit(db, business_id=business_id, actor_id=_actor(ctx),
          action="deal.line_items", entity_type="deal",
          entity_id=deal.id, details={"via": ctx.source,
                                      "action": action})
    db.flush()
    db.refresh(deal)
    items = sorted(deal.line_items, key=lambda i: i.sort_order)
    return {"business_id": business_id, "deal_id": deal.id,
            "action": action, "currency": deal.currency,
            "line_items": [serialize_line(i) for i in items],
            **line_totals(items)}


_PRODUCT_FIELDS = ("name", "description", "product_type",
                   "pricing_model", "price_minor", "currency",
                   "setup_fee_minor", "trial_days", "vat_rate_bps",
                   "is_active", "external_price_id", "sort_order")


def _upsert_product_parse(ctx, args):
    from .routers.deals import (ProductIn, ProductPatch, get_product,
                                validate_product_values)
    business_id = _bid(ctx)
    data = {k: args[k] for k in _PRODUCT_FIELDS if k in args}
    product_id = _str(args, "product_id", 64)
    product = None
    if product_id:
        product = get_product(ctx.db, business_id, product_id)
        body = _parse(ProductPatch, data)
        data = body.model_dump(exclude_unset=True)
    else:
        body = _parse(ProductIn, data)
        data = body.model_dump(exclude_unset=True)
        data.setdefault("name", body.name)
    validate_product_values(data)
    return business_id, product, data


def _upsert_product_preview(ctx, args):
    business_id, product, data = _upsert_product_parse(ctx, args)
    snapshots = 0
    if product:
        snapshots = ctx.db.query(func.count(DealLineItem.id)).filter_by(
            business_id=business_id, product_id=product.id).scalar() or 0
    return {"business_id": business_id,
            "action": "update" if product else "create",
            "product_id": product.id if product else None,
            "fields": sorted(data.keys()),
            "existing_line_item_snapshots_untouched": snapshots}


def _upsert_product(ctx, args):
    business_id, product, data = _upsert_product_parse(ctx, args)
    created = product is None
    if created:
        product = Product(business_id=business_id, **data)
        ctx.db.add(product); ctx.db.flush()
    else:
        for key, value in data.items():
            setattr(product, key, value)
        ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="product.created" if created else "product.updated",
          entity_type="product", entity_id=product.id,
          details={"via": ctx.source, "fields": sorted(data.keys())})
    ctx.db.flush()
    return _product_out(product, created=created, updated=not created)


# ------------------------------------------- exit reasons (write side)
def exit_reasons_write(ctx, args):
    """Write side of crm_exit_reasons (dual-mode tool registered in
    mcp_tools_read.py): create/update/deactivate, confirm tier,
    pipelines.manage scope enforced by mcp_service mode checks."""
    from .routers.deals import EXIT_CATEGORIES, ExitReasonIn
    business_id = _bid(ctx)
    action = _enum(args, "action", {"create", "update", "delete"},
                   required=True)
    reason = None
    reason_id = _str(args, "reason_id", 64)
    if reason_id:
        reason = ctx.db.query(ExitReason).filter_by(
            id=reason_id, business_id=business_id).first()
        if not reason:
            raise _not_found("Exit reason")
    if action == "create":
        body = _parse(ExitReasonIn, {
            k: args[k] for k in ("name", "category", "is_active",
                                 "sort_order") if k in args})
        if body.category not in EXIT_CATEGORIES:
            raise _bad("Invalid exit reason category")
        clash = (ctx.db.query(ExitReason)
                 .filter_by(business_id=business_id)
                 .filter(func.lower(ExitReason.name)
                         == body.name.lower()).first())
        if clash:
            raise HTTPException(409, "Exit reason with this name "
                                     "already exists")
        reason = ExitReason(business_id=business_id,
                            **body.model_dump())
        ctx.db.add(reason); ctx.db.flush()
        audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
              action="exit_reason.create", entity_type="exit_reason",
              entity_id=reason.id, details={"via": ctx.source})
        return {"id": reason.id, "business_id": business_id,
                "name": reason.name, "category": reason.category,
                "is_active": reason.is_active,
                "sort_order": reason.sort_order, "created": True}
    if reason is None:
        raise _bad("reason_id is required")
    if action == "update":
        if args.get("name"):
            name = _str(args, "name", 160)
            clash = (ctx.db.query(ExitReason)
                     .filter_by(business_id=business_id)
                     .filter(func.lower(ExitReason.name) == name.lower(),
                             ExitReason.id != reason.id).first())
            if clash:
                raise HTTPException(409, "Exit reason with this name "
                                         "already exists")
            reason.name = name
        if args.get("category"):
            if args["category"] not in EXIT_CATEGORIES:
                raise _bad("Invalid exit reason category")
            reason.category = args["category"]
        if args.get("is_active") is not None:
            if not isinstance(args["is_active"], bool):
                raise _bad("is_active must be a boolean")
            reason.is_active = args["is_active"]
        if args.get("sort_order") is not None:
            if isinstance(args["sort_order"], bool) or \
                    not isinstance(args["sort_order"], int):
                raise _bad("sort_order must be an integer")
            reason.sort_order = args["sort_order"]
        ctx.db.flush()
        audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
              action="exit_reason.update", entity_type="exit_reason",
              entity_id=reason.id, details={"via": ctx.source})
        return {"id": reason.id, "business_id": business_id,
                "name": reason.name, "category": reason.category,
                "is_active": reason.is_active,
                "sort_order": reason.sort_order, "updated": True}
    reason.is_active = False
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="exit_reason.delete", entity_type="exit_reason",
          entity_id=reason.id, details={"via": ctx.source})
    return {"ok": True, "reason_id": reason.id, "deactivated": True,
            "business_id": business_id}


def exit_reasons_write_preview(ctx, args):
    from .routers.deals import EXIT_CATEGORIES
    business_id = _bid(ctx)
    action = _enum(args, "action", {"create", "update", "delete"},
                   required=True)
    if action in ("update", "delete"):
        reason_id = _str(args, "reason_id", 64, required=True)
        if not ctx.db.query(ExitReason).filter_by(
                id=reason_id, business_id=business_id).first():
            raise _not_found("Exit reason")
    if action == "create":
        _str(args, "name", 160, required=True)
    if args.get("category") and args["category"] not in EXIT_CATEGORIES:
        raise _bad("Invalid exit reason category")
    return {"business_id": business_id, "action": action,
            "name": _str(args, "name", 160),
            "reason_id": _str(args, "reason_id", 64),
            "category": _str(args, "category", 60)}


# ================================================================ registry
_reg("crm_create_contact", "contacts", "contacts.edit", "auto",
     "Create a contact in one business (find-or-create by email/"
     "external id, idempotent; existing contact is returned, not "
     "duplicated). Tags/lists by id or inline-created name, company "
     "by id or name/domain.",
     _CONTACT_FIELDS, _create_contact, _create_contact_preview)
_reg("crm_update_contact", "contacts", "contacts.edit", "auto",
     "Update a contact's fields, lifecycle, owner, company, custom "
     "fields; tag_ids/list_ids replace memberships, tag_names/"
     "list_names add. Lifecycle/tag/list changes emit automation "
     "events.",
     {"contact_business_id": _s("Contact-business id."),
      **_CONTACT_FIELDS},
     _update_contact, _update_contact_preview,
     required=("contact_business_id",))
_reg("crm_delete_contact", "contacts", "contacts.delete", "confirm",
     "Soft-delete a contact (confirm; preview shows linked deals/"
     "subscriptions/invoices/conversations). Sequences and automation "
     "enrollments are stopped.",
     {"contact_business_id": _s("Contact-business id.")},
     _delete_contact, _delete_contact_preview,
     required=("contact_business_id",))
_reg("crm_bulk_upsert_contacts", "contacts", "contacts.edit", "confirm",
     "Bulk upsert up to 500 contacts (confirm; dry_run preview gives "
     "exact would-create/update/skip/fail counts). Per-row results; "
     "conflict_policy last_write|skip_older; tags/lists/lifecycle/"
     "owner per row.",
     {"contacts": _arr("Contact rows (max 500).",
                       {"type": "object"}),
      "conflict_policy": {"type": "string",
                          "enum": ["last_write", "skip_older"]}},
     _bulk_upsert, _bulk_upsert_preview, required=("contacts",), rate=2)
_reg("crm_bulk_contacts", "contacts", "contacts.edit", "confirm",
     "Bulk action on existing contacts (confirm; dry_run preview "
     "with exact found/not-found counts): add_tag, remove_tag, "
     "add_list, remove_list, set_lifecycle, assign_owner, delete "
     "(soft; needs contacts.delete).",
     {"action": {"type": "string",
                 "enum": sorted(_BULK_ACTIONS)},
      "contact_business_ids": _arr("Contact-business ids (max 5000)."),
      "tag_id": _s("Tag id."), "tag_name": _s("Tag name (inline-create "
                                              "on add_tag)."),
      "list_id": _s("List id."),
      "list_name": _s("List name (inline-create on add_list)."),
      "lifecycle_stage": _s("Target lifecycle for set_lifecycle."),
      "owner_user_id": _s("Owner user id for assign_owner."),
      "clear_owner": _b("Clear owner instead of assigning.")},
     _bulk_contacts, _bulk_contacts_preview,
     required=("action", "contact_business_ids"), rate=2)
_reg("crm_manage_tags", "contacts", "contacts.edit", "auto",
     "Create (idempotent inline-create), rename, attach/detach many "
     "contacts, or delete a tag.",
     {"action": {"type": "string",
                 "enum": ["create", "rename", "attach", "detach",
                          "delete"]},
      "tag_id": _s("Tag id."), "name": _s("Tag name."),
      "new_name": _s("New name for rename."),
      "color": _s("Hex color #RRGGBB."),
      "contact_business_ids": _arr("Contacts for attach/detach.")},
     lambda ctx, args: _manage_named(ctx, args, "tag"),
     _manage_named_preview("tag"), required=("action",))
_reg("crm_manage_lists", "contacts", "contacts.edit", "auto",
     "Create (idempotent inline-create), rename, attach/detach many "
     "contacts, or delete a list.",
     {"action": {"type": "string",
                 "enum": ["create", "rename", "attach", "detach",
                          "delete"]},
      "list_id": _s("List id."), "name": _s("List name."),
      "new_name": _s("New name for rename."),
      "description": _s("List description."),
      "contact_business_ids": _arr("Contacts for attach/detach.")},
     lambda ctx, args: _manage_named(ctx, args, "list"),
     _manage_named_preview("list"), required=("action",))
_reg("crm_manage_segments", "contacts", "contacts.edit", "auto",
     "Create/update/delete/preview a saved segment. Rules: {match: "
     "all|any, conditions: [{field, op, value}]} over lifecycle/"
     "email_status/lead_score/source/owner/company/country/city/"
     "language/tag_id/list_id; referenced rows must be in the "
     "business. Returns live contact_count.",
     {"action": {"type": "string",
                 "enum": ["create", "update", "delete", "preview"]},
      "segment_id": _s("Segment id (update/delete)."),
      "name": _s("Segment name."),
      "rules": {"type": "object",
                "description": "{match, conditions:[{field,op,value}]}"}},
     _manage_segments, _manage_segments_preview, required=("action",))
_reg("crm_upsert_company", "contacts", "contacts.edit", "auto",
     "Create or update a company (by company_id, else dedupe on "
     "case-insensitive name or normalized domain).",
     {"company_id": _s("Company id to update."), **_COMPANY_FIELDS},
     _upsert_company, _upsert_company_preview)
_reg("crm_add_contact_note", "contacts", "contacts.edit", "auto",
     "Add an internal note to a contact.",
     {"contact_business_id": _s("Contact-business id."),
      "body": _s("Note body."), "pinned": _b("Pin the note.")},
     _add_note, _add_note_preview,
     required=("contact_business_id", "body"))
_reg("crm_merge_contacts", "contacts", "contacts.delete", "confirm",
     "Merge a duplicate contact into a target (confirm; preview "
     "shows what moves: tags/lists/custom fields/notes/timeline/"
     "deals/subscriptions/invoices/conversations). Source is "
     "soft-deleted.",
     {"source_id": _s("Duplicate contact-business id (loser)."),
      "target_id": _s("Surviving contact-business id."),
      "source_contact_business_id": _s("Alias for source_id."),
      "target_contact_business_id": _s("Alias for target_id.")},
     _merge_contacts, _merge_preview)

_PAYMENT_PROPS = {
    "payment_status": {"type": "string",
                       "enum": ["unpaid", "partial", "partially_paid",
                                "paid"],
                       "description": "Won-deal payment status. Omit "
                                      "on crm_mark_deal_won to stay "
                                      "unpaid."},
    "payment_amount_minor": _i(
        "TOTAL paid toward the deal, integer minor units (required "
        "for partial; defaults to amount due for paid; >= due "
        "becomes paid)."),
    "payment_paid_at": _s("ISO date/datetime the money arrived."),
    "payment_method": {"type": "string",
                       "enum": ["bank", "cash", "card", "other",
                                "bank_transfer", "manual", "stripe"],
                       "description": "How it was paid."},
}
_reg("crm_create_deal", "deals", "deals.edit", "auto",
     "Create a deal with contact/company/products and price "
     "snapshots. Pipeline defaults to the business default, stage "
     "to its first stage; a Won stage marks it won, a Lost stage is "
     "rejected (use crm_mark_deal_lost). Creating into a Won stage "
     "accepts payment_status paid/partial (+ payment_amount_minor/"
     "payment_paid_at/payment_method) exactly like REST, recording "
     "a real succeeded Payment; paid/partial on an open stage is "
     "rejected.",
     {"pipeline_id": _s("Pipeline id."),
      "pipeline_name": _s("Pipeline name."),
      "stage_id": _s("Stage id."), "stage_name": _s("Stage name."),
      **_DEAL_FIELDS, **_PAYMENT_PROPS},
     _create_deal, _create_deal_preview, required=("title",))
_reg("crm_update_deal", "deals", "deals.edit", "auto",
     "Update deal title/value fields/probability/close date/owner/"
     "next action/tags; line_items replaces the line items. Stage "
     "changes go through crm_move_deal_stage / won / lost tools.",
     {"deal_id": _s("Deal id."), **_DEAL_FIELDS},
     _update_deal, _update_deal_preview, required=("deal_id",))
_reg("crm_move_deal_stage", "deals", "deals.edit", "auto",
     "Move a deal to another open stage; writes immutable stage "
     "history and emits deal_stage_changed. Moving out of Won "
     "reverses the won-deal payment (voids the deal Payment, cancels "
     "won_deal subscriptions, back to unpaid). Won/Lost stages are "
     "rejected here (confirm-tier won/lost tools).",
     {"deal_id": _s("Deal id."), "stage_id": _s("Target stage id."),
      "stage_name": _s("Target stage name."),
      "note": _s("Stage-history note.")},
     _move_deal, _move_deal_preview, required=("deal_id",))
_EXIT_PROPS = {
    "reason_id": _s("Exit reason id in this business."),
    "category": _s("Exit category: price|timing|no_reply|competitor|"
                   "not_interested|no_budget|wrong_fit|"
                   "chose_alternative|no_need|missing_feature|"
                   "trust_concern|other (reason_id or category "
                   "required)."),
    "note": _s("Exit note."), "competitor": _s("Competitor name."),
    "follow_up_date": _s("ISO follow-up date/datetime."),
}
_reg("crm_mark_deal_won", "deals", "deals.edit", "confirm",
     "Mark a deal won (confirm; preview shows totals, the "
     "subscription/project outcome and any payment). Moves to the "
     "pipeline Won stage with stage history. Optional payment_status "
     "paid/partial (+ payment_amount_minor/payment_paid_at/"
     "payment_method) records a real succeeded Payment so collected "
     "revenue moves and recurring lines start an active won_deal "
     "subscription (MRR); omitted = won but unpaid. On an already-won "
     "deal a payment payload still applies.",
     {"deal_id": _s("Deal id."), "won_reason": _s("Won reason."),
      **_PAYMENT_PROPS},
     _mark_won, _mark_won_preview, required=("deal_id",))
_reg("crm_set_deal_payment_status", "deals", "deals.edit", "confirm",
     "Set a WON deal's payment status (confirm; preview shows amount "
     "due / paid / outstanding after). paid/partial creates a real "
     "succeeded Payment (source='deal', top-up only when invoice "
     "money already counts) and starts active won_deal subscriptions "
     "for recurring lines; unpaid voids the deal payment and cancels "
     "those subscriptions. payment_amount_minor is the TOTAL paid "
     "toward the deal (required for partial).",
     {"deal_id": _s("Deal id (must be won)."), **_PAYMENT_PROPS},
     _set_payment, _set_payment_preview,
     required=("deal_id", "payment_status"))
_reg("crm_mark_deal_lost", "deals", "deals.edit", "confirm",
     "Mark a deal lost/disqualified/archived (confirm) with a "
     "required exit reason (+ optional competitor/follow-up). Moves "
     "to the Lost stage with stage history and a DealExit record. "
     "Leaving Won reverses the won-deal payment first.",
     {"deal_id": _s("Deal id."),
      "exit_type": {"type": "string",
                    "enum": ["lost", "disqualified", "archived"]},
      **_EXIT_PROPS},
     _mark_lost, _mark_lost_preview, required=("deal_id",))
_reg("crm_delete_deal", "deals", "deals.delete", "confirm",
     "Soft-delete a deal (confirm) with a required exit reason; "
     "preview shows linked line items/subscriptions/invoices.",
     {"deal_id": _s("Deal id."), **_EXIT_PROPS},
     _delete_deal, _delete_deal_preview, required=("deal_id",))
_reg("crm_manage_pipeline_stages", "deals", "pipelines.manage",
     "confirm",
     "Manage pipelines/stages (confirm): create_pipeline (optional "
     "stages), update_pipeline, archive_pipeline (blocked by open "
     "deals), create_stage (optional position), update_stage, "
     "reorder_stages, delete_stage (move_to_stage_id required when "
     "deals are in it; deals keep stage history).",
     {"action": {"type": "string",
                 "enum": ["create_pipeline", "update_pipeline",
                          "archive_pipeline", "create_stage",
                          "update_stage", "reorder_stages",
                          "delete_stage"]},
      "pipeline_id": _s("Pipeline id."),
      "pipeline_name": _s("Pipeline name."),
      "name": _s("Pipeline/stage name."),
      "description": _s("Pipeline description."),
      "is_default": _b("Make this the default pipeline."),
      "status": _s("Pipeline status active|archived."),
      "stages": _arr("Stages for create_pipeline.",
                     {"type": "object"}),
      "stage_id": _s("Stage id."), "stage_name": _s("Stage name."),
      "stage_ids": _arr("Exact stage order for reorder_stages."),
      "move_to_stage_id": _s("Where deals go on delete_stage."),
      "position": _i("Insert position for create_stage (0-based)."),
      "color": _s("Stage hex color #RRGGBB."),
      "probability": _i("Stage probability 0-100."),
      "is_won": _b("Won stage."), "is_lost": _b("Lost stage."),
      "stale_after_days": _i("Stale threshold in days.")},
     _manage_stages, _manage_stages_preview, required=("action",))
_reg("crm_deal_line_items", "deals", "deals.edit", "auto",
     "Add/remove/replace/update line items on an open deal; prices "
     "snapshot from the product unless explicitly given. Returns "
     "items + MRR/one-time/setup totals in minor units.",
     {"deal_id": _s("Deal id."),
      "action": {"type": "string",
                 "enum": ["add", "remove", "replace", "update"]},
      "line_items": _arr("Items for add/replace.", _LINE_ITEM),
      "line_item_id": _s("Item id for remove/update."),
      "name": _s("Item name (update)."),
      "quantity": _i("Quantity (update)."),
      "unit_price_minor": _i("Unit price minor units (update)."),
      "interval": _s("one_time|monthly|yearly|hourly|usage (update)."),
      "discount_percent": _i("Discount percent (update)."),
      "setup_fee_minor": _i("Setup fee minor units (update)."),
      "trial_days": _i("Trial days (update).")},
     _deal_line_items, _line_items_preview,
     required=("deal_id", "action"))
_reg("crm_upsert_product", "deals", "products.manage", "confirm",
     "Create or update a product/plan (confirm; preview counts "
     "existing line-item snapshots, which are never rewritten). "
     "Money is integer minor units + currency.",
     {"product_id": _s("Product id to update."),
      "name": _s("Product name."), "description": _s("Description."),
      "product_type": _s("saas_plan|service|one_time|retainer|hourly|"
                         "add_on."),
      "pricing_model": _s("one_time|monthly|yearly|hourly|usage."),
      "price_minor": _i("Price in minor units."),
      "currency": _s("3-letter currency code."),
      "setup_fee_minor": _i("Setup fee in minor units."),
      "trial_days": _i("Trial days."), "vat_rate_bps": _i("VAT bps."),
      "is_active": _b("Active."), "sort_order": _i("Sort order.")},
     _upsert_product, _upsert_product_preview)
