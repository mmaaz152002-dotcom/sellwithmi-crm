"""MCP P5: finance + projects/tasks/calendar/booking write tools
(docs/MCP.md sections 3.7-3.8, docs/MCP-PROMPTS.md P5).

Catalog tools (12): ledger create/update/delete/bulk, manage
subscription, record payment, create/update project, create/update
task, log time, manage booking page - plus the write side of the
dual-mode crm_finance_categories (registered in mcp_tools_read.py).
Two tools were added to the catalog in P5 because the underlying
features exist and were asked for explicitly: crm_manage_invoice
(create/update/send/mark-paid/void; mark-paid records a real payment,
send only marks sent exactly like REST - no email is faked) and
crm_import_ledger (execute side of the P1 import preview). Calendar
has no event entity in the CRM (it aggregates tasks/bookings/deal
actions/renewals), so a calendar event is created as a task with
start_at/due_at via crm_create_task and shows in crm_calendar.

Thin adapter rule: handlers reuse the finance/projects router helpers
(_create_ledger_entry/_apply_ledger_update/_automatic_core_fields,
build_invoice_lines/create_invoice/recompute_invoice,
create_subscription_record/subscription_mrr, finance_import parser +
duplicate keys, project_service instantiate/create_task_record/
spawn_recurring, productivity validate_booking_page) so MCP numbers
and rules match REST exactly. Handlers never commit - mcp_service
owns the transaction, confirm/dry-run preview savepoint rollback,
idempotency, toggles, scopes, tiers, rate limits, usage + audit.

Money: integer minor units + currency everywhere; float/str/bool
amounts are rejected before any pydantic coercion. Finance writes
are confirm-tier with a confirm floor and a required idempotency key
(server generates + echoes when omitted; replay never double-records
revenue). Automatic payments stay annotation-only and undeletable.
Every tool acts on exactly one business; cross-business references
fail not_found/validation and never leak. Project/time money fields
require finance.view (role + API-key scope) to set and are stripped
from output without it.
"""
import base64
import json
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pydantic import ValidationError

from .audit import audit
from .finance_import import MAX_FILE_BYTES, parse_import_file
from .finance_ledger import (derived_payment_category, ensure_category,
                             ensure_default_categories, is_manual_payment,
                             normalize_name, serialize_category)
from .mcp_registry import ToolContext, ToolError, register_tool
from .models import (Booking, BookingPage, Business, Expense,
                     FinanceCategory, Invoice, Payment,
                     Project, ProjectMember, ProjectStage,
                     ProjectTemplate, Subscription, Task, TaskAssignee,
                     TaskChecklistItem, TaskComment, TimeEntry)
from .permissions import has_permission
from .project_service import (DEFAULT_STAGES, create_stages,
                              create_task_record, ensure_templates,
                              instantiate_template, notify, parse_mentions,
                              spawn_recurring)
from .routers import finance as fin
from .routers import projects as proj
from .routers.contacts import check_company, check_owner, get_cb
from .routers.deals import get_deal, get_product
from .routers.productivity import (BookingPageIn, booking_page_dict,
                                   validate_booking_page)

LEDGER_CURRENCIES = {"HUF", "EUR", "USD"}


def _bad(message, details=None, status=422):
    return ToolError("validation_failed", message, status=status,
                     details=details or {})


def _not_found(label="Record"):
    return ToolError("not_found", f"{label} not found", status=404)


def _actor(ctx):
    return ctx.actor_user_id


def _bid(ctx: ToolContext) -> str:
    """Exactly one business: the selected/bound one, or the only
    authorized one. 'all' never reaches here as a target for writes
    (authorized set would hold several and this raises)."""
    if ctx.business_id and ctx.business_id in ctx.business_ids:
        return ctx.business_id
    if len(ctx.business_ids) == 1:
        return ctx.business_ids[0]
    raise _bad("business_id is required: these tools act on exactly "
               "one business")


def _resolve(ctx, model, record_id, label):
    """Row scoped to the authorized set; an explicit business_id that
    does not own it is not_found (isolation, never a leak)."""
    if not record_id:
        raise _bad(f"{label.lower()}_id is required")
    row = (ctx.db.query(model)
           .filter(model.id == record_id,
                   model.business_id.in_(ctx.business_ids),
                   model.deleted_at.is_(None)).first())
    if row is None:
        raise _not_found(label)
    if ctx.business_id and ctx.business_id != row.business_id:
        raise _not_found(label)
    return row.business_id, row


def _can(ctx, business_id, permission):
    """Secondary permission: role AND (for API keys) matching scope."""
    if not has_permission(ctx.roles.get(business_id) or "", permission):
        return False
    if ctx.scopes is None or "mcp" in ctx.scopes:
        return True
    return (f"crm:{permission}" in ctx.scopes
            or permission in ctx.scopes)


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
    """Strict integer: floats (even 100.0), strings and bools are
    rejected - money is integer minor units, never coerced."""
    value = args.get(key, default)
    if value is None:
        if required:
            raise _bad(f"{key} is required")
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise _bad(f"{key} must be an integer (minor units, no floats)")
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


def _str_list(args, key, max_items=200):
    value = args.get(key)
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) > max_items
            or any(not isinstance(v, str) or not v for v in value)):
        raise _bad(f"{key} must be a list of at most {max_items} "
                   "non-empty strings")
    return list(dict.fromkeys(value))


def _currency(args, key="currency", default=None, required=False):
    value = _str(args, key, 3, required=required)
    if value is None:
        return default
    value = value.upper()
    if value not in LEDGER_CURRENCIES:
        raise _bad(f"{key} must be HUF, EUR or USD")
    return value


def _parse(model, data, label="payload"):
    """Pydantic-validate a nested/derived payload; money fields are
    pre-checked with _int by callers so floats never coerce."""
    try:
        return model(**data)
    except ValidationError as exc:
        errors = [{"field": ".".join(str(p) for p in e["loc"]),
                   "message": e["msg"]} for e in exc.errors()[:20]]
        raise _bad(f"Invalid {label}", details={"errors": errors})


def _pick(args, keys):
    return {k: args[k] for k in keys if k in args}


def _strip(item, *keys):
    return {k: v for k, v in item.items() if k not in keys}


def _audit(ctx, business_id, action, entity_type, entity_id,
           details=None):
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action=action, entity_type=entity_type, entity_id=entity_id,
          details={"via": ctx.source, **(details or {})})
    ctx.db.flush()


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


def _obj(desc):
    return {"type": "object", "description": desc,
            "additionalProperties": True}


_BID = {"business_id": _s(
    "Business id this tool applies to (required when the caller can "
    "access several businesses; never spans businesses). API keys "
    "are bound to one business.")}
_MONEY = "Integer minor units (e.g. 4000 = 40.00). Floats rejected."


def _reg(name, group, scope, tier, description, properties, handler,
         preview=None, required=(), money=False, bulk=False):
    register_tool(
        name=name, group=group, read_write="write", scope=scope,
        approval_tier=tier, tier_floor=tier, default_enabled=True,
        description=description,
        input_schema={"type": "object",
                      "properties": {**_BID, **properties},
                      "required": list(required),
                      "additionalProperties": False},
        handler=handler, preview_handler=preview,
        rate_limit_per_minute=2 if bulk else None,
        require_idempotency=money)


# ================================================================ ledger
_LEDGER_FIELDS = {
    "entry_type": _s("income|expense."),
    "date": _s("Entry date (ISO date/datetime)."),
    "category": _s("Category name (created/reused if new)."),
    "description": _s("Description/title."),
    "counterparty": _s("Counterparty (expense vendor)."),
    "account": _s("Account name."),
    "amount_minor": _i("Positive amount. " + _MONEY),
    "currency": _s("HUF|EUR|USD (default: business currency)."),
    "status": _s("paid|pending|overdue (default paid)."),
    "recurring_interval": _s("none|monthly|yearly."),
    "method": _s("card|bank_transfer|cash|stripe|manual."),
    "due_date": _s("Due date for pending/overdue expenses (ISO)."),
    "project_id": _s("Expense only: link to a project in this "
                     "business (profitability)."),
}
_LEDGER_KEYS = tuple(_LEDGER_FIELDS)


def _ledger_data(ctx, business_id, args, *, create):
    data = _pick(args, _LEDGER_KEYS)
    if "amount_minor" in data:
        _int(args, "amount_minor", lo=1, hi=10 ** 12, required=create)
    if create:
        _enum(args, "entry_type", {"income", "expense"}, required=True)
        if not args.get("date"):
            raise _bad("date is required")
        _int(args, "amount_minor", lo=1, hi=10 ** 12, required=True)
    project_id = data.pop("project_id", None)
    body = _parse(fin.LedgerIn if create else fin.LedgerPatch, data,
                  "ledger entry")
    out = body.model_dump(exclude_unset=not create)
    if create:
        business = ctx.db.get(Business, business_id)
        out["currency"] = _currency(args) or (
            business.currency if business
            and business.currency in LEDGER_CURRENCIES else "HUF")
    elif "currency" in out and out["currency"]:
        out["currency"] = _currency(args)
    fin._validate_ledger_values(
        out.get("entry_type") or ("income" if not create else None),
        out.get("currency"), out.get("status"),
        out.get("recurring_interval"), out.get("method"))
    if project_id:
        if create and out.get("entry_type") != "expense":
            raise _bad("project_id only links expense entries")
        project = (ctx.db.query(Project)
                   .filter_by(id=project_id, business_id=business_id)
                   .filter(Project.deleted_at.is_(None)).first())
        if not project:
            raise _not_found("Project")
    return out, project_id


def _ledger_row(ctx, args):
    record_type = _enum(args, "record_type", {"payment", "expense"},
                        required=True)
    record_id = _str(args, "record_id", 64, required=True)
    model = Payment if record_type == "payment" else Expense
    business_id, row = _resolve(ctx, model, record_id, "Ledger entry")
    return business_id, record_type, row


def _ledger_create(ctx, args):
    business_id = _bid(ctx)
    data, project_id = _ledger_data(ctx, business_id, args, create=True)
    record_type, row = fin._create_ledger_entry(
        ctx.db, business_id, data, source="ledger_manual",
        user_id=_actor(ctx))
    if project_id and record_type == "expense":
        row.project_id = project_id
        ctx.db.flush()
    _audit(ctx, business_id, "finance.ledger_created", record_type,
           row.id, {"entry_type": data["entry_type"],
                    "amount_minor": data["amount_minor"],
                    "currency": data["currency"]})
    item = fin._ledger_item_for(ctx.db, record_type, row)
    return {"business_id": business_id, "created": True, "item": item,
            "signed_amount_minor": item["amount_minor"],
            "currency": item["currency"]}


def _ledger_create_preview(ctx, args):
    # Exact preview: apply inside the service savepoint (rolled back).
    out = _ledger_create(ctx, args)
    return {"business_id": out["business_id"], "action": "create",
            "item": out["item"],
            "signed_amount_minor": out["signed_amount_minor"],
            "currency": out["currency"],
            "note": "Confirm to record this entry. Amount is integer "
                    "minor units; expense entries are negative in "
                    "the ledger."}


def _ledger_update_parse(ctx, args):
    business_id, record_type, row = _ledger_row(ctx, args)
    data, project_id = _ledger_data(ctx, business_id, args,
                                    create=False)
    expected = "income" if record_type == "payment" else "expense"
    if data.get("entry_type") and data["entry_type"] != expected:
        raise _bad("entry_type cannot be changed")
    if project_id and record_type != "expense":
        raise _bad("project_id only links expense entries")
    automatic = record_type == "payment" and not is_manual_payment(row)
    if automatic:
        changed = fin._automatic_core_fields(row, data)
        if changed:
            raise _bad(
                "Automatic payments can only be annotated "
                "(category, account, description); core fields "
                f"cannot change: {sorted(changed)}",
                details={"core_fields": sorted(changed)})
    return business_id, record_type, row, data, project_id, automatic


def _ledger_update(ctx, args):
    (business_id, record_type, row, data, project_id,
     automatic) = _ledger_update_parse(ctx, args)
    ensure_default_categories(ctx.db, business_id)
    fin._apply_ledger_update(ctx.db, business_id, record_type, row,
                             data)
    if "project_id" in args and record_type == "expense":
        row.project_id = project_id
    ctx.db.flush()
    _audit(ctx, business_id, "finance.ledger_updated", record_type,
           row.id, {"fields": sorted(data), "automatic": automatic})
    item = fin._ledger_item_for(ctx.db, record_type, row)
    return {"business_id": business_id, "updated": True, "item": item,
            "automatic": automatic,
            "annotation_only": automatic}


def _ledger_update_preview(ctx, args):
    business_id, record_type, row, data, _p, automatic = \
        _ledger_update_parse(ctx, args)
    before = fin._ledger_item_for(ctx.db, record_type, row)
    out = _ledger_update(ctx, args)  # savepoint: rolled back
    return {"business_id": business_id, "action": "update",
            "before": before, "after": out["item"],
            "changed_fields": sorted(data), "automatic": automatic,
            "annotation_only": automatic}


def _ledger_delete_parse(ctx, args):
    business_id, record_type, row = _ledger_row(ctx, args)
    if record_type == "payment" and not is_manual_payment(row):
        raise _bad("Automatic payments cannot be deleted from the "
                   "ledger", status=422)
    return business_id, record_type, row


def _ledger_delete(ctx, args):
    business_id, record_type, row = _ledger_delete_parse(ctx, args)
    item = fin._ledger_item_for(ctx.db, record_type, row)
    row.deleted_at = fin.now()
    ctx.db.flush()
    _audit(ctx, business_id, "finance.ledger_deleted", record_type,
           row.id, {"amount_minor": item["amount_minor"],
                    "currency": item["currency"]})
    return {"business_id": business_id, "deleted": True,
            "soft_delete": True, "record_type": record_type,
            "record_id": row.id, "item": item}


def _ledger_delete_preview(ctx, args):
    business_id, record_type, row = _ledger_delete_parse(ctx, args)
    return {"business_id": business_id, "action": "delete",
            "soft_delete": True,
            "item": fin._ledger_item_for(ctx.db, record_type, row),
            "note": "Confirm to soft-delete this entry; totals "
                    "exclude it immediately."}


# ------------------------------------------------------------ bulk ledger
def _bulk_parse(ctx, args):
    """Validate every op before applying anything (atomic). All ops
    must target the one selected business (write-tool isolation);
    per-row errors are returned structured, nothing is applied."""
    creates = args.get("creates") or []
    updates = args.get("updates") or []
    deletes = args.get("deletes") or []
    for key, value in (("creates", creates), ("updates", updates),
                       ("deletes", deletes)):
        if not isinstance(value, list) or len(value) > 2000:
            raise _bad(f"{key} must be a list of at most 2000 ops")
    total = len(creates) + len(updates) + len(deletes)
    if total == 0:
        raise _bad("Give at least one create, update or delete op")
    if total > 2000:
        raise _bad("Bulk ledger is limited to 2000 operations")
    op_businesses = {op.get("business_id") for op in
                     creates + updates + deletes
                     if isinstance(op, dict) and op.get("business_id")}
    if ctx.business_id:
        business_id = _bid(ctx)
    elif len(op_businesses) == 1 and \
            next(iter(op_businesses)) in ctx.business_ids:
        business_id = next(iter(op_businesses))
    else:
        business_id = _bid(ctx)
    errors, seen_clients, seen_targets = [], set(), set()

    def err(client_id, field, message):
        errors.append({"client_id": client_id, "field": field,
                       "message": message})

    def check_op(op):
        if not isinstance(op, dict):
            err(None, "op", "Each op must be an object")
            return None
        cid = op.get("client_id")
        if isinstance(cid, bool) or not isinstance(cid, (str, int)) \
                or (isinstance(cid, str) and not cid.strip()):
            err(cid if isinstance(cid, (str, int)) else None,
                "client_id", "client_id is required")
        elif (type(cid).__name__, cid) in seen_clients:
            err(cid, "client_id", "client_id must be unique")
        else:
            seen_clients.add((type(cid).__name__, cid))
        if op.get("business_id") and op["business_id"] != business_id:
            err(cid, "business_id",
                "All bulk ops must target the selected business")
        unknown = set(op) - set(_LEDGER_KEYS) - {
            "client_id", "business_id", "record_type", "record_id"}
        if unknown:
            err(cid, sorted(unknown)[0], "Unknown field")
        return cid

    def values(op, cid, create):
        data = {k: op[k] for k in _LEDGER_KEYS if k in op}
        try:
            parsed, project_id = _ledger_data(
                ctx, business_id, data, create=create)
            return parsed, project_id
        except ToolError as exc:
            err(cid, "values", exc.message)
            return None, None
        except HTTPException as exc:
            err(cid, "values", str(exc.detail))
            return None, None

    def load(op, cid):
        record_type = op.get("record_type")
        if record_type not in ("payment", "expense"):
            err(cid, "record_type",
                "record_type must be payment or expense")
            return None, None
        record_id = op.get("record_id")
        if not isinstance(record_id, str) or not record_id:
            err(cid, "record_id", "record_id is required")
            return record_type, None
        if (record_type, record_id) in seen_targets:
            err(cid, "record_id",
                "Record appears more than once in this bulk save")
        seen_targets.add((record_type, record_id))
        model = Payment if record_type == "payment" else Expense
        row = (ctx.db.query(model)
               .filter_by(id=record_id, business_id=business_id)
               .filter(model.deleted_at.is_(None)).first())
        if row is None:
            err(cid, "record_id", "Ledger entry not found")
        return record_type, row

    plan = {"creates": [], "updates": [], "deletes": []}
    for op in creates:
        cid = check_op(op)
        if cid is None and not isinstance(op, dict):
            continue
        data, project_id = values(op, cid, True)
        if data is not None:
            plan["creates"].append((cid, data, project_id))
    for op in updates:
        cid = check_op(op)
        if not isinstance(op, dict):
            continue
        record_type, row = load(op, cid)
        data, project_id = values(op, cid, False)
        if row is not None and data is not None:
            expected = "income" if record_type == "payment" \
                else "expense"
            if data.get("entry_type") and \
                    data["entry_type"] != expected:
                err(cid, "entry_type", "entry_type cannot be changed")
            if record_type == "payment" and not is_manual_payment(row):
                for field in fin._automatic_core_fields(row, data):
                    err(cid, field,
                        "Automatic payments can only be annotated "
                        "(category, account, description)")
            plan["updates"].append(
                (cid, record_type, row, data, project_id))
    for op in deletes:
        cid = check_op(op)
        if not isinstance(op, dict):
            continue
        record_type, row = load(op, cid)
        if row is not None:
            if record_type == "payment" and not is_manual_payment(row):
                err(cid, "record_id",
                    "Automatic payments cannot be deleted")
            plan["deletes"].append((cid, record_type, row))
    if errors:
        raise _bad("Bulk ledger failed validation; no changes were "
                   "applied", details={"errors": errors[:100],
                                       "error_count": len(errors)})
    return business_id, plan


def _bulk_apply(ctx, args):
    business_id, plan = _bulk_parse(ctx, args)
    ensure_default_categories(ctx.db, business_id)
    created, updated, deleted = [], [], []
    for cid, data, project_id in plan["creates"]:
        record_type, row = fin._create_ledger_entry(
            ctx.db, business_id, data, source="ledger_manual",
            user_id=_actor(ctx))
        if project_id and record_type == "expense":
            row.project_id = project_id
            ctx.db.flush()
        created.append({"client_id": cid,
                        "item": fin._ledger_item_for(
                            ctx.db, record_type, row)})
    for cid, record_type, row, data, project_id in plan["updates"]:
        fin._apply_ledger_update(ctx.db, business_id, record_type,
                                 row, data)
        if project_id and record_type == "expense":
            row.project_id = project_id
        ctx.db.flush()
        updated.append({"client_id": cid,
                        "item": fin._ledger_item_for(
                            ctx.db, record_type, row)})
    for cid, record_type, row in plan["deletes"]:
        row.deleted_at = fin.now()
        deleted.append({"client_id": cid, "record_type": record_type,
                        "record_id": row.id})
    ctx.db.flush()
    counts = {"created": len(created), "updated": len(updated),
              "deleted": len(deleted)}
    _audit(ctx, business_id, "finance.ledger_bulk_saved", "business",
           business_id, counts)
    totals = {}
    for entry in created + updated:
        item = entry["item"]
        totals[item["currency"]] = totals.get(item["currency"], 0) \
            + item["amount_minor"]
    return {"business_id": business_id, "created": created,
            "updated": updated, "deleted": deleted, "counts": counts,
            "signed_totals_by_currency": totals, "atomic": True}


def _bulk_preview(ctx, args):
    out = _bulk_apply(ctx, args)  # savepoint: rolled back
    return {"business_id": out["business_id"], "action": "bulk_ledger",
            "counts": out["counts"],
            "signed_totals_by_currency":
                out["signed_totals_by_currency"],
            "created": out["created"][:50],
            "updated": out["updated"][:50],
            "deleted": out["deleted"][:50],
            "atomic": True,
            "note": "All-or-nothing: any row error applies nothing."}


# ------------------------------------------------------------ import
def _import_parse(ctx, args):
    business_id = _bid(ctx)
    filename = _str(args, "filename", 200) or "import.csv"
    content_text, content_b64 = args.get("content_text"), \
        args.get("content_base64")
    if bool(content_text) == bool(content_b64):
        raise _bad("Give exactly one of content_text (CSV) or "
                   "content_base64 (CSV/XLSX)")
    if content_text:
        if not isinstance(content_text, str):
            raise _bad("content_text must be a string")
        content = content_text.encode()
    else:
        try:
            content = base64.b64decode(str(content_b64), validate=True)
        except Exception:
            raise _bad("content_base64 is not valid base64")
    if len(content) > MAX_FILE_BYTES:
        raise _bad("File is larger than 5 MB")
    mapping = args.get("mapping")
    if mapping is not None and not isinstance(mapping, dict):
        raise _bad("mapping must be an object")
    default_currency = _currency(args, "default_currency",
                                 default="HUF")
    try:
        parsed = parse_import_file(content, filename, mapping or None,
                                   default_currency)
    except ValueError as exc:
        raise _bad(str(exc))
    business = ctx.db.get(Business, business_id)
    keys = {normalize_name(business.name), normalize_name(business.slug),
            business.id}
    for row in parsed["rows"]:
        if row.get("business"):
            if normalize_name(row["business"]) not in keys and \
                    row["business"] != business_id:
                row["errors"].append(
                    "Business column does not match this business")
        row["business_id"] = business_id
        row["business_name"] = business.name
        row["valid"] = not row["errors"]
    seen = set()
    for pay in (ctx.db.query(Payment)
                .filter_by(business_id=business_id)
                .filter(Payment.deleted_at.is_(None)).all()):
        seen.add(fin._duplicate_key(
            business_id, "income", pay.paid_at, pay.amount_minor,
            pay.description, pay.account,
            derived_payment_category(pay), pay.currency))
    for exp in (ctx.db.query(Expense)
                .filter_by(business_id=business_id)
                .filter(Expense.deleted_at.is_(None)).all()):
        seen.add(fin._duplicate_key(
            business_id, "expense", exp.expense_date, exp.amount_minor,
            exp.title or exp.vendor or exp.category, exp.account,
            exp.category, exp.currency))
    duplicates = 0
    for row in parsed["rows"]:
        if not row["valid"]:
            continue
        key = fin._duplicate_key(
            business_id, row["entry_type"], row["date"],
            row["amount_minor"], row["description"], row["account"],
            row["category"], row["currency"])
        if key in seen:
            row["duplicate"] = True
            duplicates += 1
        else:
            seen.add(key)
    valid = sum(1 for r in parsed["rows"] if r["valid"])
    parsed["summary"] = {"total": len(parsed["rows"]), "valid": valid,
                         "invalid": len(parsed["rows"]) - valid,
                         "duplicates": duplicates}
    return business_id, parsed


def _import_apply(ctx, args):
    business_id, parsed = _import_parse(ctx, args)
    skip_duplicates = _bool(args, "skip_duplicates", True)
    created = skipped = errors = 0
    results = []
    for row in parsed["rows"]:
        if not row["valid"]:
            errors += 1
            results.append({"row_number": row["row_number"],
                            "outcome": "error",
                            "errors": row["errors"]})
            continue
        if row.get("duplicate") and skip_duplicates:
            skipped += 1
            results.append({"row_number": row["row_number"],
                            "outcome": "skipped_duplicate",
                            "errors": []})
            continue
        try:
            with ctx.db.begin_nested():
                record_type, entry = fin._create_ledger_entry(
                    ctx.db, business_id, {
                        "entry_type": row["entry_type"],
                        "date": datetime.fromisoformat(row["date"]),
                        "category": row["category"],
                        "description": row["description"],
                        "counterparty": row["counterparty"],
                        "account": row["account"],
                        "amount_minor": row["amount_minor"],
                        "currency": row["currency"],
                        "status": row["status"],
                        "recurring_interval":
                            row["recurring_interval"]},
                    source="ledger_import", user_id=_actor(ctx))
        except Exception as exc:  # per-row failure must not sink file
            errors += 1
            results.append({"row_number": row["row_number"],
                            "outcome": "error",
                            "errors": [str(exc)[:300]]})
            continue
        created += 1
        results.append({"row_number": row["row_number"],
                        "outcome": "created",
                        "record_type": record_type,
                        "record_id": entry.id,
                        "business_id": business_id, "errors": []})
    summary = {"created": created, "skipped": skipped,
               "errors": errors,
               "duplicates": parsed["summary"]["duplicates"],
               "total": parsed["summary"]["total"],
               "valid": parsed["summary"]["valid"],
               "invalid": parsed["summary"]["invalid"]}
    _audit(ctx, business_id, "finance.ledger_imported", "business",
           business_id, {"created": created, "skipped": skipped,
                         "errors": errors})
    return {"business_id": business_id, **summary, "summary": summary,
            "rows": results[:200], "rows_total": len(results),
            "note": parsed.get("note")}


def _import_preview(ctx, args):
    business_id, parsed = _import_parse(ctx, args)
    skip = _bool(args, "skip_duplicates", True)
    would_create = sum(1 for r in parsed["rows"] if r["valid"]
                       and not (skip and r.get("duplicate")))
    totals = {}
    for row in parsed["rows"]:
        if row["valid"] and not (skip and row.get("duplicate")):
            signed = row["amount_minor"] if \
                row["entry_type"] == "income" else -row["amount_minor"]
            totals[row["currency"]] = totals.get(row["currency"], 0) \
                + signed
    return {"business_id": business_id, "action": "import_ledger",
            "summary": parsed["summary"],
            "would_create": would_create,
            "would_skip_duplicates":
                parsed["summary"]["duplicates"] if skip else 0,
            "signed_totals_by_currency": totals,
            "mapping": parsed.get("mapping"),
            "note": "Confirm to import. Use crm_import_ledger_preview "
                    "for row-level detail first."}


# ------------------------------------------------------------ categories
def finance_categories_write(ctx, args):
    """Write side of crm_finance_categories (dual-mode, registered in
    mcp_tools_read.py): create/update/delete, finance.edit, confirm."""
    action = _enum(args, "action", {"create", "update", "delete"},
                   required=True)
    if action == "create":
        business_id = _bid(ctx)
        body = _parse(fin.CategoryIn, _pick(
            args, ("name", "kind", "color", "sort_order")), "category")
        if body.kind not in {"income", "expense"}:
            raise _bad("kind must be income or expense")
        ensure_default_categories(ctx.db, business_id)
        existing = (ctx.db.query(FinanceCategory)
                    .filter_by(business_id=business_id, kind=body.kind,
                               name_normalized=normalize_name(body.name))
                    .first())
        if existing and existing.deleted_at is None:
            raise _bad("Category already exists for this business",
                       status=409)
        cat = ensure_category(ctx.db, business_id, body.name.strip(),
                              body.kind, source="manual")
        if body.color:
            cat.color = body.color
        if body.sort_order is not None:
            cat.sort_order = body.sort_order
        ctx.db.flush()
        _audit(ctx, business_id, "finance.category_created",
               "finance_category", cat.id,
               {"name": cat.name, "kind": cat.kind})
        return {**serialize_category(ctx.db, cat), "created": True}
    category_id = _str(args, "category_id", 64, required=True)
    business_id, cat = _resolve(ctx, FinanceCategory, category_id,
                                "Category")
    if action == "delete":
        cat.deleted_at = fin.now()
        cat.is_default = False  # explicit delete: never revived
        ctx.db.flush()
        _audit(ctx, business_id, "finance.category_deleted",
               "finance_category", cat.id)
        return {"business_id": business_id, "deleted": True,
                "id": cat.id, "name": cat.name, "kind": cat.kind,
                "note": "Entries keep their text category."}
    body = _parse(fin.CategoryPatch, _pick(
        args, ("name", "kind", "color", "sort_order")), "category")
    data = body.model_dump(exclude_unset=True)
    if data.get("kind") and data["kind"] != cat.kind:
        raise _bad("Category kind cannot be changed")
    if data.get("name"):
        clash = (ctx.db.query(FinanceCategory)
                 .filter_by(business_id=business_id, kind=cat.kind,
                            name_normalized=normalize_name(data["name"]))
                 .filter(FinanceCategory.id != cat.id,
                         FinanceCategory.deleted_at.is_(None)).first())
        if clash:
            raise _bad("Category already exists for this business",
                       status=409)
        cat.name = data["name"].strip()
        cat.name_normalized = normalize_name(data["name"])
    if "color" in data:
        cat.color = data["color"]
    if data.get("sort_order") is not None:
        cat.sort_order = data["sort_order"]
    ctx.db.flush()
    _audit(ctx, business_id, "finance.category_updated",
           "finance_category", cat.id)
    return {**serialize_category(ctx.db, cat), "updated": True,
            "note": "Renaming does not rewrite existing entries."}


def finance_categories_write_preview(ctx, args):
    # Exact preview: run the write inside the service savepoint
    # (rolled back), so duplicates/clashes fail before a token.
    out = finance_categories_write(ctx, args)
    return {"business_id": out["business_id"],
            "action": args.get("action"), "category": out}

# ================================================================ subscriptions
_SUB_FIELDS = {
    "action": _s("create|update|pause|resume|cancel|change_plan."),
    "subscription_id": _s("Subscription id (all actions except create)."),
    "contact_business_id": _s("Contact-business id."),
    "company_id": _s("Company id."),
    "product_id": _s("Recurring product/plan id (snapshot price)."),
    "deal_id": _s("Deal id."),
    "owner_user_id": _s("Owner user id (member)."),
    "name": _s("Subscription/plan name."),
    "interval": _s("monthly|yearly."),
    "unit_price_minor": _i("Unit price. " + _MONEY),
    "quantity": _i("Quantity (default 1)."),
    "discount_percent": _i("Discount percent 0-100."),
    "currency": _s("HUF|EUR|USD."),
    "vat_rate_bps": _i("VAT basis points (2700 = 27%)."),
    "trial_days": _i("Trial days (create; MRR 0 while trial)."),
    "start_at": _s("Start datetime (ISO)."),
    "create_invoice": _b("Also create first-period draft invoice "
                         "(active subscriptions only)."),
    "at_period_end": _b("Cancel at period end instead of now."),
    "reason": _s("Cancel reason."),
}
_SUB_KEYS = tuple(_SUB_FIELDS)


def _sub_out(ctx, sub, **extra):
    item = _strip(fin.serialize_subscription(ctx.db, sub, detail=True),
                  "external_subscription_id")
    item["events"] = [{k: v for k, v in e.items()
                       if k != "details"} | {
        "details": {kk: vv for kk, vv in (e.get("details") or {}).items()
                    if kk != "external_subscription_id"}}
        for e in item.get("events", [])]
    return {"business_id": sub.business_id, "subscription": item,
            "mrr_minor": item["mrr_minor"], "currency": sub.currency,
            **extra}


def _sub_create_plan(ctx, business_id, args):
    for key in ("unit_price_minor", "quantity", "discount_percent",
                "vat_rate_bps", "trial_days"):
        if key in args:
            _int(args, key, lo=0)
    body = _parse(fin.SubscriptionIn, _pick(args, (
        "contact_business_id", "company_id", "product_id", "deal_id",
        "owner_user_id", "name", "interval", "unit_price_minor",
        "quantity", "discount_percent", "currency", "vat_rate_bps",
        "trial_days", "start_at", "create_invoice")), "subscription")
    if body.interval and body.interval not in fin.SUB_INTERVALS:
        raise _bad("Subscription interval must be monthly or yearly")
    name, interval, price = body.name, body.interval, \
        body.unit_price_minor
    currency, vat, trial = body.currency, body.vat_rate_bps, \
        body.trial_days
    if body.product_id:
        product = get_product(ctx.db, business_id, body.product_id)
        if product.pricing_model not in fin.SUB_INTERVALS:
            raise _bad("Product is not a recurring plan")
        name = name or product.name
        interval = interval or product.pricing_model
        price = product.price_minor if price is None else price
        currency = currency or product.currency
        vat = product.vat_rate_bps if vat is None else vat
        trial = product.trial_days if trial is None else trial
    if not name or not interval or price is None:
        raise _bad("Subscription needs a product or name, interval "
                   "and unit_price_minor")
    currency = (currency or "EUR").upper()
    if currency not in LEDGER_CURRENCIES:
        raise _bad("currency must be HUF, EUR or USD")
    if body.contact_business_id:
        get_cb(ctx.db, business_id, body.contact_business_id)
    check_company(ctx.db, business_id, body.company_id)
    check_owner(ctx.db, business_id, body.owner_user_id)
    if body.deal_id:
        get_deal(ctx.db, business_id, body.deal_id)
    return body, {"name": name, "interval": interval,
                  "unit_price_minor": price, "currency": currency,
                  "vat_rate_bps": vat or 0, "trial_days": trial or 0}


def _mrr_for(status, interval, price, quantity, discount):
    probe = Subscription(status=status, interval=interval,
                         unit_price_minor=price, quantity=quantity,
                         discount_percent=discount)
    return fin.subscription_mrr(probe)


def _sub_parse(ctx, args):
    action = _enum(args, "action",
                   {"create", "update", "pause", "resume", "cancel",
                    "change_plan"}, required=True)
    if action == "create":
        business_id = _bid(ctx)
        body, plan = _sub_create_plan(ctx, business_id, args)
        status = "trial" if plan["trial_days"] else "active"
        mrr = _mrr_for(status, plan["interval"],
                       plan["unit_price_minor"], body.quantity,
                       body.discount_percent)
        return {"action": action, "business_id": business_id,
                "body": body, "plan": plan, "status": status,
                "mrr_before_minor": 0, "mrr_after_minor": mrr}
    sub_id = _str(args, "subscription_id", 64, required=True)
    business_id, sub = _resolve(ctx, Subscription, sub_id,
                                "Subscription")
    mrr_before = fin.subscription_mrr(sub)
    plan = {}
    if action == "pause" and sub.status not in {
            "active", "past_due", "trial"}:
        raise _bad(f"Cannot pause a {sub.status} subscription")
    if action == "resume" and sub.status != "paused":
        raise _bad("Only a paused subscription can resume")
    if action == "cancel" and sub.status == "cancelled":
        raise _bad("Subscription already cancelled")
    if action == "change_plan":
        if sub.status == "cancelled":
            raise _bad("Cannot change a cancelled subscription")
        for key in ("unit_price_minor", "quantity",
                    "discount_percent", "vat_rate_bps"):
            if key in args:
                _int(args, key, lo=0)
        body = _parse(fin.ChangePlanIn, _pick(args, (
            "product_id", "name", "interval", "unit_price_minor",
            "quantity", "discount_percent", "vat_rate_bps")),
            "change plan")
        if body.interval and body.interval not in fin.SUB_INTERVALS:
            raise _bad("Interval must be monthly or yearly")
        plan = {"name": sub.name, "interval": sub.interval,
                "unit_price_minor": sub.unit_price_minor,
                "quantity": sub.quantity,
                "discount_percent": sub.discount_percent,
                "vat_rate_bps": sub.vat_rate_bps,
                "product_id": sub.product_id, "body": body}
        if body.product_id:
            product = get_product(ctx.db, business_id, body.product_id)
            if product.pricing_model not in fin.SUB_INTERVALS:
                raise _bad("Product is not a recurring plan")
            plan.update(
                product_id=product.id, name=body.name or product.name,
                interval=body.interval or product.pricing_model,
                unit_price_minor=(product.price_minor
                                  if body.unit_price_minor is None
                                  else body.unit_price_minor),
                vat_rate_bps=(product.vat_rate_bps
                              if body.vat_rate_bps is None
                              else body.vat_rate_bps))
        else:
            if body.name:
                plan["name"] = body.name
            if body.interval:
                plan["interval"] = body.interval
            if body.unit_price_minor is not None:
                plan["unit_price_minor"] = body.unit_price_minor
            if body.vat_rate_bps is not None:
                plan["vat_rate_bps"] = body.vat_rate_bps
        if body.quantity is not None:
            plan["quantity"] = body.quantity
        if body.discount_percent is not None:
            plan["discount_percent"] = body.discount_percent
    if action == "update":
        for key in ("quantity", "discount_percent"):
            if key in args:
                _int(args, key, lo=0)
        body = _parse(fin.SubscriptionPatch, _pick(args, (
            "owner_user_id", "quantity", "discount_percent")),
            "subscription update")
        check_owner(ctx.db, business_id, body.owner_user_id)
        plan = {"body": body,
                "quantity": body.quantity if body.quantity is not None
                else sub.quantity,
                "discount_percent": (body.discount_percent
                                     if body.discount_percent
                                     is not None
                                     else sub.discount_percent)}
    # MRR after
    if action == "pause":
        mrr_after = 0
    elif action == "resume":
        mrr_after = _mrr_for("active", sub.interval,
                             sub.unit_price_minor, sub.quantity,
                             sub.discount_percent)
    elif action == "cancel":
        at_end = _bool(args, "at_period_end", False) and \
            sub.status in {"active", "past_due"}
        plan["at_period_end"] = at_end
        mrr_after = mrr_before if at_end else 0
    elif action == "change_plan":
        mrr_after = _mrr_for(sub.status, plan["interval"],
                             plan["unit_price_minor"], plan["quantity"],
                             plan["discount_percent"])
    elif action == "update":
        mrr_after = _mrr_for(sub.status, sub.interval,
                             sub.unit_price_minor, plan["quantity"],
                             plan["discount_percent"])
    else:
        mrr_after = mrr_before
    return {"action": action, "business_id": business_id, "sub": sub,
            "plan": plan, "mrr_before_minor": mrr_before,
            "mrr_after_minor": mrr_after}


def _sub_preview(ctx, args):
    p = _sub_parse(ctx, args)
    out = {"business_id": p["business_id"], "action": p["action"],
           "mrr_before_minor": p["mrr_before_minor"],
           "mrr_after_minor": p["mrr_after_minor"],
           "mrr_delta_minor": p["mrr_after_minor"]
           - p["mrr_before_minor"]}
    if p["action"] == "create":
        out.update(name=p["plan"]["name"],
                   interval=p["plan"]["interval"],
                   unit_price_minor=p["plan"]["unit_price_minor"],
                   currency=p["plan"]["currency"],
                   status=p["status"],
                   trial_days=p["plan"]["trial_days"],
                   create_invoice=bool(p["body"].create_invoice
                                       and p["status"] == "active"),
                   snapshot_note="Price is snapshotted; later catalog "
                                 "changes do not rewrite it.")
    else:
        sub = p["sub"]
        out.update(subscription_id=sub.id, name=sub.name,
                   from_status=sub.status, currency=sub.currency,
                   unit_price_minor=sub.unit_price_minor,
                   interval=sub.interval)
        if p["action"] == "change_plan":
            out["to"] = {k: p["plan"][k] for k in (
                "name", "interval", "unit_price_minor", "quantity",
                "discount_percent", "product_id")}
        if p["action"] == "cancel":
            out["at_period_end"] = p["plan"].get("at_period_end",
                                                 False)
    return out


def _sub_manage(ctx, args):
    p = _sub_parse(ctx, args)
    business_id, action = p["business_id"], p["action"]
    actor = _actor(ctx)
    if action == "create":
        body, plan = p["body"], p["plan"]
        sub = fin.create_subscription_record(
            ctx.db, business_id, name=plan["name"],
            interval=plan["interval"],
            unit_price_minor=plan["unit_price_minor"],
            quantity=body.quantity,
            discount_percent=body.discount_percent,
            currency=plan["currency"],
            vat_rate_bps=plan["vat_rate_bps"],
            contact_business_id=body.contact_business_id,
            company_id=body.company_id, product_id=body.product_id,
            deal_id=body.deal_id, owner_user_id=body.owner_user_id,
            trial_days=plan["trial_days"], start_at=body.start_at,
            source="manual", actor_id=actor)
        invoice = None
        if body.create_invoice and sub.status == "active":
            invoice = fin.create_invoice(
                ctx.db, business_id,
                lines=[fin.subscription_invoice_line(
                    sub, fin.aware(sub.current_period_start))],
                currency=sub.currency,
                contact_business_id=sub.contact_business_id,
                company_id=sub.company_id, subscription_id=sub.id,
                deal_id=sub.deal_id, owner_user_id=sub.owner_user_id,
                source="manual",
                period_start=sub.current_period_start)
        fin.finance_timeline(
            ctx.db, business_id, sub.contact_business_id,
            sub.company_id, actor, "subscription_created",
            f"Subscription started: {sub.name}",
            {"subscription_id": sub.id, "status": sub.status})
        _audit(ctx, business_id, "finance.subscription_created",
               "subscription", sub.id,
               {"mrr_minor": p["mrr_after_minor"]})
        return _sub_out(ctx, sub, created=True,
                        mrr_before_minor=0,
                        mrr_after_minor=p["mrr_after_minor"],
                        mrr_delta_minor=p["mrr_after_minor"],
                        invoice=(_invoice_out(ctx, invoice)["invoice"]
                                 if invoice else None))
    sub = p["sub"]
    if action == "update":
        body = p["plan"]["body"]
        for field, value in body.model_dump(exclude_unset=True).items():
            setattr(sub, field, value)
        ctx.db.flush()
        _audit(ctx, business_id, "finance.subscription_updated",
               "subscription", sub.id)
    elif action == "pause":
        sub.status = "paused"
        fin.sub_event(ctx.db, sub, "paused", actor, {})
        fin.finance_timeline(
            ctx.db, business_id, sub.contact_business_id,
            sub.company_id, actor, "subscription_paused",
            f"Subscription paused: {sub.name}")
        ctx.db.flush()
        _audit(ctx, business_id, "finance.subscription_paused",
               "subscription", sub.id)
    elif action == "resume":
        moment = fin.now()
        sub.status = "active"
        sub.current_period_start = moment
        sub.current_period_end = fin.add_interval(moment, sub.interval)
        sub.next_billing_at = sub.current_period_end
        fin.sub_event(ctx.db, sub, "resumed", actor, {})
        fin.finance_timeline(
            ctx.db, business_id, sub.contact_business_id,
            sub.company_id, actor, "subscription_resumed",
            f"Subscription resumed: {sub.name}")
        ctx.db.flush()
        _audit(ctx, business_id, "finance.subscription_resumed",
               "subscription", sub.id)
    elif action == "cancel":
        reason = _str(args, "reason", 500)
        sub.cancel_reason = reason
        if p["plan"].get("at_period_end"):
            sub.cancel_at_period_end = True
            fin.sub_event(ctx.db, sub, "cancel_scheduled", actor,
                          {"reason": reason})
            title = f"Subscription will cancel at period end: {sub.name}"
        else:
            sub.status = "cancelled"
            sub.cancelled_at = fin.now()
            sub.cancel_at_period_end = False
            sub.next_billing_at = None
            fin.sub_event(ctx.db, sub, "cancelled", actor,
                          {"reason": reason})
            title = f"Subscription cancelled: {sub.name}"
        fin.finance_timeline(
            ctx.db, business_id, sub.contact_business_id,
            sub.company_id, actor, "subscription_cancelled", title,
            {"reason": reason})
        ctx.db.flush()
        _audit(ctx, business_id, "finance.subscription_cancelled",
               "subscription", sub.id,
               {"at_period_end": bool(p["plan"].get("at_period_end"))})
    elif action == "change_plan":
        old = {"name": sub.name, "interval": sub.interval,
               "unit_price_minor": sub.unit_price_minor,
               "quantity": sub.quantity,
               "discount_percent": sub.discount_percent,
               "mrr_minor": p["mrr_before_minor"]}
        for key in ("product_id", "name", "interval",
                    "unit_price_minor", "quantity",
                    "discount_percent", "vat_rate_bps"):
            setattr(sub, key, p["plan"][key])
        ctx.db.flush()
        fin.sub_event(ctx.db, sub, "plan_changed", actor,
                      {"from": old,
                       "to": {**{k: p["plan"][k] for k in (
                           "name", "interval", "unit_price_minor",
                           "quantity", "discount_percent")},
                           "mrr_minor": p["mrr_after_minor"]},
                       "mrr_delta_minor": p["mrr_after_minor"]
                       - p["mrr_before_minor"]})
        fin.finance_timeline(
            ctx.db, business_id, sub.contact_business_id,
            sub.company_id, actor, "subscription_plan_changed",
            f"Subscription changed: {old['name']} → {sub.name}")
        ctx.db.flush()
        _audit(ctx, business_id, "finance.subscription_plan_changed",
               "subscription", sub.id,
               {"mrr_delta_minor": p["mrr_after_minor"]
                - p["mrr_before_minor"]})
    return _sub_out(ctx, sub, action=action,
                    mrr_before_minor=p["mrr_before_minor"],
                    mrr_after_minor=p["mrr_after_minor"],
                    mrr_delta_minor=p["mrr_after_minor"]
                    - p["mrr_before_minor"])


# ================================================================ invoices
_INVOICE_FIELDS = {
    "action": _s("create|update|send|mark_paid|void."),
    "invoice_id": _s("Invoice id (all actions except create)."),
    "contact_business_id": _s("Contact-business id."),
    "company_id": _s("Company id."),
    "subscription_id": _s("Subscription id."),
    "deal_id": _s("Deal id."),
    "owner_user_id": _s("Owner user id (member)."),
    "currency": _s("HUF|EUR|USD (default EUR)."),
    "issue_date": _s("Issue date (ISO)."),
    "due_date": _s("Due date (ISO; default issue + 14 days)."),
    "notes": _s("Invoice notes."),
    "line_items": _arr(
        "Lines [{product_id?, subscription_id?, name?, quantity, "
        "unit_price_minor, discount_percent, vat_rate_bps}]; product "
        "price/name/VAT snapshot when omitted. Amounts integer "
        "minor units.", {"type": "object"}),
    "method": _s("mark_paid payment method: card|bank_transfer|cash|"
                 "stripe|manual (default manual)."),
    "paid_at": _s("mark_paid payment date (ISO)."),
    "amount_minor": _i("mark_paid amount (default: full balance). "
                       + _MONEY),
}
_LINE_KEYS = {"product_id", "subscription_id", "name", "quantity",
              "unit_price_minor", "discount_percent", "vat_rate_bps"}


def _invoice_out(ctx, inv, **extra):
    item = _strip(fin.serialize_invoice(ctx.db, inv, detail=True),
                  "notes")
    item["payments"] = [_strip(p, "external_id")
                        for p in item.get("payments", [])]
    return {"business_id": inv.business_id, "invoice": item,
            "total_minor": inv.total_minor,
            "balance_minor": item["balance_minor"],
            "currency": inv.currency, "status": inv.status, **extra}


def _invoice_lines(ctx, business_id, args):
    raw = args.get("line_items")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
        raise _bad("line_items must be a list of 1-100 lines")
    inputs = []
    for n, line in enumerate(raw):
        if not isinstance(line, dict):
            raise _bad(f"line_items[{n}] must be an object")
        unknown = set(line) - _LINE_KEYS
        if unknown:
            raise _bad(f"line_items[{n}] unknown fields: "
                       f"{sorted(unknown)}")
        for key in ("quantity", "unit_price_minor",
                    "discount_percent", "vat_rate_bps"):
            if key in line and line[key] is not None:
                _int(line, key, lo=0)
        inputs.append(_parse(fin.InvoiceLineIn, line,
                             f"line_items[{n}]"))
    return fin.build_invoice_lines(ctx.db, business_id, inputs)


def _invoice_parse(ctx, args):
    action = _enum(args, "action",
                   {"create", "update", "send", "mark_paid", "void"},
                   required=True)
    if action == "create":
        business_id = _bid(ctx)
        currency = _currency(args, default="EUR")
        body = _parse(fin.InvoiceIn, {
            **_pick(args, ("contact_business_id", "company_id",
                           "subscription_id", "deal_id",
                           "owner_user_id", "issue_date", "due_date",
                           "notes")),
            "currency": currency,
            "line_items": [{"name": "placeholder",
                            "unit_price_minor": 0}]}, "invoice")
        if body.contact_business_id:
            get_cb(ctx.db, business_id, body.contact_business_id)
        check_company(ctx.db, business_id, body.company_id)
        check_owner(ctx.db, business_id, body.owner_user_id)
        if body.subscription_id:
            fin.get_subscription(ctx.db, business_id,
                                 body.subscription_id)
        if body.deal_id:
            get_deal(ctx.db, business_id, body.deal_id)
        lines = _invoice_lines(ctx, business_id, args)
        return {"action": action, "business_id": business_id,
                "body": body, "currency": currency, "lines": lines,
                "total_minor": sum(li.line_total_minor for li in lines),
                "subtotal_minor": sum(li.line_subtotal_minor
                                      for li in lines),
                "vat_minor": sum(li.line_vat_minor for li in lines)}
    invoice_id = _str(args, "invoice_id", 64, required=True)
    business_id, inv = _resolve(ctx, Invoice, invoice_id, "Invoice")
    plan = {}
    if action == "update":
        if inv.status != "draft":
            raise _bad("Only draft invoices can be edited")
        body = _parse(fin.InvoicePatch, _pick(
            args, ("due_date", "notes")), "invoice update")
        plan["body"] = body
        if "line_items" in args and args["line_items"] is not None:
            plan["lines"] = _invoice_lines(ctx, business_id, args)
            plan["total_minor"] = sum(
                li.line_total_minor for li in plan["lines"])
    elif action == "send":
        if inv.status != "draft":
            raise _bad(f"Cannot send a {inv.status} invoice")
    elif action == "void":
        if inv.amount_paid_minor > 0:
            raise _bad("Cannot void an invoice with payments; "
                       "refund first")
        if inv.status in {"void", "paid"}:
            raise _bad(f"Cannot void a {inv.status} invoice")
    elif action == "mark_paid":
        if inv.status == "void":
            raise _bad("Cannot pay a void invoice")
        balance = fin.invoice_balance(inv)
        if balance <= 0:
            raise _bad("Invoice has no balance due", status=409)
        amount = _int(args, "amount_minor", lo=1, hi=10 ** 12) \
            if "amount_minor" in args else balance
        if amount > balance:
            raise _bad("Payment exceeds invoice balance")
        method = _enum(args, "method", fin.PAYMENT_METHODS,
                       default="manual")
        paid_at = None
        if args.get("paid_at"):
            paid_at = _parse(fin.PaymentIn, {
                "amount_minor": amount, "paid_at": args["paid_at"]},
                "payment").paid_at
        plan.update(amount_minor=amount, method=method,
                    paid_at=paid_at, balance_before_minor=balance,
                    balance_after_minor=balance - amount)
    return {"action": action, "business_id": business_id, "inv": inv,
            "plan": plan}


def _invoice_preview(ctx, args):
    p = _invoice_parse(ctx, args)
    out = {"business_id": p["business_id"], "action": p["action"]}
    if p["action"] == "create":
        out.update(currency=p["currency"],
                   subtotal_minor=p["subtotal_minor"],
                   vat_minor=p["vat_minor"],
                   total_minor=p["total_minor"],
                   line_count=len(p["lines"]), status="draft",
                   lines=[{"name": li.name, "quantity": li.quantity,
                           "unit_price_minor": li.unit_price_minor,
                           "line_total_minor": li.line_total_minor}
                          for li in p["lines"]],
                   snapshot_note="Line prices are snapshotted.")
    else:
        inv = p["inv"]
        out.update(invoice_id=inv.id, number=inv.number,
                   from_status=inv.status, currency=inv.currency,
                   total_minor=inv.total_minor,
                   balance_minor=fin.invoice_balance(inv))
        if p["action"] == "send":
            out.update(to_status="sent",
                       email_delivery="not_sent_by_this_tool",
                       note="Marks the invoice sent (same as REST); "
                            "it does not email the customer.")
        if p["action"] == "mark_paid":
            out.update(amount_minor=p["plan"]["amount_minor"],
                       method=p["plan"]["method"],
                       balance_after_minor=
                       p["plan"]["balance_after_minor"],
                       note="Records a real succeeded payment; "
                            "idempotent replay never double-counts.")
        if p["action"] == "update" and "total_minor" in p["plan"]:
            out["new_total_minor"] = p["plan"]["total_minor"]
    return out


def _invoice_manage(ctx, args):
    p = _invoice_parse(ctx, args)
    business_id, action, actor = p["business_id"], p["action"], \
        _actor(ctx)
    if action == "create":
        body = p["body"]
        inv = fin.create_invoice(
            ctx.db, business_id, lines=p["lines"],
            currency=p["currency"],
            contact_business_id=body.contact_business_id,
            company_id=body.company_id,
            subscription_id=body.subscription_id, deal_id=body.deal_id,
            owner_user_id=body.owner_user_id,
            issue_date=body.issue_date, due_date=body.due_date,
            notes=body.notes, source="manual")
        fin.finance_timeline(
            ctx.db, business_id, inv.contact_business_id,
            inv.company_id, actor, "invoice_created",
            f"Invoice {inv.number} created",
            {"invoice_id": inv.id, "total_minor": inv.total_minor,
             "currency": inv.currency})
        _audit(ctx, business_id, "finance.invoice_created", "invoice",
               inv.id, {"total_minor": inv.total_minor,
                        "currency": inv.currency})
        return _invoice_out(ctx, inv, created=True, action=action)
    inv = p["inv"]
    if action == "update":
        body = p["plan"]["body"]
        if body.due_date is not None:
            inv.due_date = fin.aware(body.due_date)
        if body.notes is not None:
            inv.notes = body.notes
        if "lines" in p["plan"]:
            inv.line_items = p["plan"]["lines"]
            inv.subtotal_minor = sum(li.line_subtotal_minor
                                     for li in inv.line_items)
            inv.vat_minor = sum(li.line_vat_minor
                                for li in inv.line_items)
            inv.total_minor = sum(li.line_total_minor
                                  for li in inv.line_items)
        ctx.db.flush()
        _audit(ctx, business_id, "finance.invoice_updated", "invoice",
               inv.id)
        return _invoice_out(ctx, inv, updated=True, action=action)
    if action == "send":
        inv.status = "sent"
        inv.sent_at = fin.now()
        fin.recompute_invoice(ctx.db, inv)
        fin.finance_timeline(
            ctx.db, business_id, inv.contact_business_id,
            inv.company_id, actor, "invoice_sent",
            f"Invoice {inv.number} marked sent")
        ctx.db.flush()
        _audit(ctx, business_id, "finance.invoice_sent", "invoice",
               inv.id)
        return _invoice_out(ctx, inv, action=action,
                            email_delivery="not_sent_by_this_tool")
    if action == "void":
        inv.status = "void"
        ctx.db.flush()
        _audit(ctx, business_id, "finance.invoice_voided", "invoice",
               inv.id)
        return _invoice_out(ctx, inv, action=action)
    # mark_paid: a real payment row (revenue source of truth).
    payment = _record_payment_apply(ctx, business_id, {
        "invoice_id": inv.id,
        "amount_minor": p["plan"]["amount_minor"],
        "currency": inv.currency, "method": p["plan"]["method"],
        "status": "succeeded", "paid_at": p["plan"]["paid_at"]})
    ctx.db.refresh(inv)
    return _invoice_out(ctx, inv, action=action,
                        payment=payment["payment"],
                        amount_minor=p["plan"]["amount_minor"])


# ================================================================ payments
_PAYMENT_FIELDS = {
    "invoice_id": _s("Invoice to pay (balance/currency enforced)."),
    "subscription_id": _s("Subscription paid for."),
    "contact_business_id": _s("Contact-business id."),
    "company_id": _s("Company id."),
    "owner_user_id": _s("Owner/salesperson user id (member)."),
    "amount_minor": _i("Positive amount. " + _MONEY),
    "currency": _s("HUF|EUR|USD (must match invoice/subscription)."),
    "method": _s("card|bank_transfer|cash|stripe|manual."),
    "status": _s("succeeded|failed|pending (default succeeded)."),
    "paid_at": _s("Payment date (ISO)."),
    "external_id": _s("External payment id; replaying it returns the "
                      "existing payment (idempotent)."),
    "description": _s("Description."),
    "category": _s("Income category (created/reused if new)."),
    "account": _s("Account name."),
    "counterparty": _s("Counterparty."),
    "recurring_interval": _s("none|monthly|yearly."),
}


def _payment_parse(ctx, args):
    """Resolve business from invoice/subscription when given, else the
    selected business; validate exactly like REST create_payment."""
    _int(args, "amount_minor", lo=1, hi=10 ** 12, required=True)
    body = _parse(fin.PaymentIn, _pick(args, tuple(_PAYMENT_FIELDS)),
                  "payment")
    if body.method not in fin.PAYMENT_METHODS:
        raise _bad("Invalid payment method")
    if body.status not in fin.PAYMENT_STATUSES:
        raise _bad("Invalid payment status")
    currency = _currency(args, default=body.currency)
    if body.recurring_interval not in {"none", "monthly", "yearly"}:
        raise _bad("Invalid recurring interval")
    inv = sub = None
    business_id = None
    if body.invoice_id:
        business_id, inv = _resolve(ctx, Invoice, body.invoice_id,
                                    "Invoice")
    if body.subscription_id:
        sub_business, sub = _resolve(ctx, Subscription,
                                     body.subscription_id,
                                     "Subscription")
        if business_id and sub_business != business_id:
            raise _not_found("Subscription")
        business_id = business_id or sub_business
    business_id = business_id or _bid(ctx)
    existing = None
    if body.external_id:
        existing = (ctx.db.query(Payment)
                    .filter_by(business_id=business_id,
                               external_id=body.external_id)
                    .filter(Payment.deleted_at.is_(None)).first())
    if not existing:
        if inv and inv.status == "void":
            raise _bad("Cannot pay a void invoice")
        if inv and currency != inv.currency:
            raise _bad("Payment currency must match invoice currency")
        if sub and currency != sub.currency:
            raise _bad("Payment currency must match subscription "
                       "currency")
        if inv and body.status == "succeeded" and \
                body.amount_minor > fin.invoice_balance(inv):
            raise _bad("Payment exceeds invoice balance")
    cb_id = body.contact_business_id or \
        (inv.contact_business_id if inv else None) or \
        (sub.contact_business_id if sub else None)
    company_id = body.company_id or \
        (inv.company_id if inv else None) or \
        (sub.company_id if sub else None)
    owner_id = body.owner_user_id or \
        (inv.owner_user_id if inv else None) or \
        (sub.owner_user_id if sub else None)
    if cb_id:
        get_cb(ctx.db, business_id, cb_id)
    check_company(ctx.db, business_id, company_id)
    check_owner(ctx.db, business_id, owner_id)
    return {"business_id": business_id, "body": body,
            "currency": currency, "inv": inv, "sub": sub,
            "cb_id": cb_id, "company_id": company_id,
            "owner_id": owner_id, "existing": existing}


def _payment_preview(ctx, args):
    p = _payment_parse(ctx, args)
    body = p["body"]
    out = {"business_id": p["business_id"], "action": "record_payment",
           "amount_minor": body.amount_minor, "currency": p["currency"],
           "method": body.method, "status": body.status,
           "invoice_id": body.invoice_id,
           "subscription_id": body.subscription_id,
           "already_recorded": bool(p["existing"]),
           "note": "Confirm to record. Payments are the revenue "
                   "source of truth; idempotent replay and external_id "
                   "replay never double-count."}
    if p["inv"]:
        out["invoice_number"] = p["inv"].number
        out["balance_before_minor"] = fin.invoice_balance(p["inv"])
        if body.status == "succeeded":
            out["balance_after_minor"] = \
                out["balance_before_minor"] - body.amount_minor
    if p["sub"]:
        out["subscription_name"] = p["sub"].name
        out["subscription_status"] = p["sub"].status
    return out


def _record_payment_apply(ctx, business_id, raw):
    """Shared by crm_record_payment and invoice mark_paid. raw values
    may already be typed (paid_at datetime) from mark_paid."""
    args = {k: (v.isoformat() if isinstance(v, datetime) else v)
            for k, v in raw.items() if v is not None}
    args["business_id"] = business_id
    p = _payment_parse(ctx, args)
    body, actor = p["body"], _actor(ctx)
    if p["existing"]:
        return {"business_id": business_id, "created": False,
                "already_recorded": True,
                "payment": _strip(
                    fin.serialize_payment(ctx.db, p["existing"]),
                    "external_id")}
    ensure_default_categories(ctx.db, business_id)
    category = (body.category or "").strip() or None
    if category:
        category = ensure_category(ctx.db, business_id, category,
                                   "income").name
    inv, sub = p["inv"], p["sub"]
    pay = Payment(
        business_id=business_id, invoice_id=body.invoice_id,
        subscription_id=body.subscription_id or
        (inv.subscription_id if inv else None),
        contact_business_id=p["cb_id"], company_id=p["company_id"],
        owner_user_id=p["owner_id"], amount_minor=body.amount_minor,
        currency=p["currency"], method=body.method, status=body.status,
        paid_at=fin.aware(body.paid_at) or fin.now(),
        external_id=body.external_id, description=body.description,
        source="manual", category=category,
        account=(body.account or "").strip() or
        ("Stripe" if body.method == "stripe" else None),
        counterparty=(body.counterparty or "").strip() or None,
        recurring_interval=body.recurring_interval)
    if not pay.category:
        pay.category = derived_payment_category(pay)
    ctx.db.add(pay)
    ctx.db.flush()
    linked_sub = sub or (fin.get_subscription(
        ctx.db, business_id, pay.subscription_id)
        if pay.subscription_id else None)
    if body.status == "failed" and linked_sub:
        linked_sub.status = "past_due"
        attempts = (ctx.db.query(Payment)
                    .filter_by(subscription_id=linked_sub.id,
                               status="failed").count())
        fin.sub_event(ctx.db, linked_sub, "payment_failed", actor,
                      {"payment_id": pay.id,
                       "amount_minor": pay.amount_minor})
        from .notification_service import notify_business_role
        notify_business_role(
            ctx.db, business_id, {"manager", "finance"},
            notification_type="payment_failed",
            title=f"Payment failed: {linked_sub.name}",
            body=f"{fin.money_text(pay.amount_minor, pay.currency)} "
                 "failed; subscription is past due.",
            entity_type="subscription", entity_id=linked_sub.id,
            link_url="/finance",
            dedupe_key=f"payment-failed:{pay.id}")
        fin.sub_event(ctx.db, linked_sub, "dunning", actor,
                      {"attempt": attempts,
                       "next_action": "retry_payment"})
    if body.status == "succeeded" and linked_sub and \
            linked_sub.status == "past_due":
        linked_sub.status = "active"
        fin.sub_event(ctx.db, linked_sub, "payment_recovered", actor,
                      {"payment_id": pay.id})
    if inv:
        fin.recompute_invoice(ctx.db, inv)
    title = (f"Payment {body.status}: "
             f"{fin.money_text(pay.amount_minor, pay.currency)}"
             + (f" for {inv.number}" if inv else ""))
    fin.finance_timeline(ctx.db, business_id, p["cb_id"],
                         p["company_id"], actor,
                         f"payment_{body.status}", title,
                         {"payment_id": pay.id})
    _audit(ctx, business_id, "finance.payment_created", "payment",
           pay.id, {"status": pay.status,
                    "amount_minor": pay.amount_minor,
                    "currency": pay.currency})
    if pay.status == "failed" and not linked_sub:
        from .notification_service import notify_business_role
        notify_business_role(
            ctx.db, business_id, {"manager", "finance"},
            notification_type="payment_failed", title="Payment failed",
            body=f"{fin.money_text(pay.amount_minor, pay.currency)} "
                 "failed.",
            entity_type="payment", entity_id=pay.id,
            link_url="/finance", dedupe_key=f"payment-failed:{pay.id}")
    if pay.status in ("succeeded", "failed"):
        from .automation_service import emit_event
        emit_event(ctx.db, business_id, f"payment_{pay.status}", {
            "contact_business_id": p["cb_id"],
            "deal_id": inv.deal_id if inv else
            (linked_sub.deal_id if linked_sub else None),
            "payment_id": pay.id, "invoice_id": pay.invoice_id,
            "subscription_id": pay.subscription_id,
            "product_id": linked_sub.product_id if linked_sub
            else None},
            event_key=f"payment_{pay.status}:{pay.id}",
            actor_id=actor)
    ctx.db.flush()
    out = {"business_id": business_id, "created": True,
           "payment": _strip(fin.serialize_payment(ctx.db, pay),
                             "external_id"),
           "amount_minor": pay.amount_minor, "currency": pay.currency}
    if inv:
        out["invoice"] = _invoice_out(ctx, inv)["invoice"]
        out["balance_minor"] = fin.invoice_balance(inv)
    if linked_sub:
        out["subscription_status"] = linked_sub.status
    return out


def _record_payment(ctx, args):
    p = _payment_parse(ctx, args)
    return _record_payment_apply(ctx, p["business_id"], args)


# ================================================================ projects
_PROJECT_FIELDS = {
    "name": _s("Project name."),
    "description": _s("Description."),
    "status": _s("planned|active|on_hold|done|archived."),
    "color": _s("Hex color."),
    "owner_user_id": _s("Owner user id (member)."),
    "member_user_ids": _arr("Member user ids (replace on update)."),
    "contact_business_id": _s("Contact-business id."),
    "company_id": _s("Company id."),
    "deal_id": _s("Deal id (create: from-deal when template/from_deal)."),
    "subscription_id": _s("Subscription id."),
    "start_at": _s("Start datetime (ISO)."),
    "due_at": _s("Due datetime (ISO)."),
    "budget_minutes": _i("Budget minutes."),
    "budget_amount_minor": _i("Budget amount (finance.view). "
                              + _MONEY),
    "hourly_rate_minor": _i("Hourly rate snapshot (finance.view). "
                            + _MONEY),
    "cost_rate_minor": _i("Cost rate snapshot (finance.view). "
                          + _MONEY),
    "currency": _s("Currency code (3 letters)."),
    "template_id": _s("Create from this project template id."),
    "template_key": _s("Create from template key (e.g. "
                       "khutbif_mosque_onboarding)."),
    "from_deal": _b("Create from deal_id (template by business, "
                    "duplicate per deal rejected)."),
}
_PROJECT_MONEY_KEYS = ("budget_amount_minor", "hourly_rate_minor",
                       "cost_rate_minor")


def _project_out(ctx, project, **extra):
    item = proj.project_dict(ctx.db, project)
    if not _can(ctx, project.business_id, "finance.view"):
        item = _strip(item, *_PROJECT_MONEY_KEYS)
        item["finance_access"] = False
    else:
        item["finance_access"] = True
    return {"business_id": project.business_id, "project": item,
            **extra}


def _check_project_money(ctx, business_id, args):
    if any(args.get(k) for k in _PROJECT_MONEY_KEYS) and \
            not _can(ctx, business_id, "finance.view"):
        raise ToolError(
            "forbidden_permission",
            "Setting project budget/rates requires finance.view",
            status=403)


def _project_create_parse(ctx, args):
    business_id = _bid(ctx)
    _check_project_money(ctx, business_id, args)
    for key in ("budget_minutes", *_PROJECT_MONEY_KEYS):
        if key in args:
            _int(args, key, lo=0)
    template_id = _str(args, "template_id", 64)
    template_key = _str(args, "template_key", 120)
    from_deal = _bool(args, "from_deal", False)
    deal = None
    if args.get("deal_id"):
        deal = get_deal(ctx.db, business_id, args["deal_id"])
    if from_deal and not deal:
        raise _bad("from_deal requires deal_id")
    template = None
    if template_id or template_key or from_deal:
        ensure_templates(ctx.db, business_id, _actor(ctx))
        if template_id:
            template = (ctx.db.query(ProjectTemplate)
                        .filter_by(id=template_id,
                                   business_id=business_id).first()
                        or ctx.db.query(ProjectTemplate).filter_by(
                            business_id=business_id,
                            template_key=template_id).first())
        elif template_key:
            template = ctx.db.query(ProjectTemplate).filter_by(
                business_id=business_id,
                template_key=template_key).first()
        else:
            business = ctx.db.get(Business, business_id)
            key = {"khutbif-ai": "khutbif_mosque_onboarding",
                   "sellwithmi": "sellwithmi_store_setup"}.get(
                       business.slug if business else "",
                       "agency_website_project")
            template = ctx.db.query(ProjectTemplate).filter_by(
                business_id=business_id, template_key=key).first()
        if not template or template.deleted_at:
            raise _not_found("Project template")
    if from_deal:
        existing = (ctx.db.query(Project)
                    .filter_by(business_id=business_id, deal_id=deal.id)
                    .filter(Project.deleted_at.is_(None)).first())
        if existing:
            raise _bad("A project already exists for this deal",
                       status=409)
    body = None
    if not template:
        _str(args, "name", 240, required=True)
        body = _parse(proj.ProjectIn, _pick(args, (
            "name", "description", "status", "color", "owner_user_id",
            "member_user_ids", "contact_business_id", "company_id",
            "deal_id", "subscription_id", "start_at", "due_at",
            "budget_minutes", "budget_amount_minor",
            "hourly_rate_minor", "cost_rate_minor", "currency")),
            "project")
        if body.status not in proj.STATUSES:
            raise _bad(f"status must be one of {sorted(proj.STATUSES)}")
        members = _str_list(args, "member_user_ids") or []
        proj.check_links(ctx.db, business_id, body.model_dump())
        proj.check_member(ctx.db, business_id, body.owner_user_id)
        for uid_ in members:
            proj.check_member(ctx.db, business_id, uid_)
    else:
        members = _str_list(args, "member_user_ids") or []
        links = _pick(args, ("contact_business_id", "company_id",
                             "deal_id", "subscription_id"))
        proj.check_links(ctx.db, business_id, links)
        proj.check_member(ctx.db, business_id,
                          _str(args, "owner_user_id", 64))
        for uid_ in members:
            proj.check_member(ctx.db, business_id, uid_)
    return {"business_id": business_id, "template": template,
            "deal": deal, "from_deal": from_deal, "body": body,
            "members": members}


def _project_create_preview(ctx, args):
    p = _project_create_parse(ctx, args)
    template = p["template"]
    return {"business_id": p["business_id"], "action": "create_project",
            "name": _str(args, "name", 240) or
            (p["deal"].title if p["deal"] and p["from_deal"] else
             template.name if template else None),
            "template_key": template.template_key if template else None,
            "template_task_count": len(json.loads(
                template.tasks or "[]")) if template else 0,
            "from_deal": p["from_deal"],
            "deal_id": p["deal"].id if p["deal"] else None}


def _project_create(ctx, args):
    p = _project_create_parse(ctx, args)
    business_id, actor = p["business_id"], _actor(ctx)
    template, deal = p["template"], p["deal"]
    if template:
        if p["from_deal"]:
            sub = (ctx.db.query(Subscription)
                   .filter_by(business_id=business_id, deal_id=deal.id)
                   .filter(Subscription.deleted_at.is_(None)).first())
            project = instantiate_template(
                ctx.db, business_id, template,
                name=_str(args, "name", 240) or deal.title,
                actor_id=actor,
                contact_business_id=deal.contact_business_id,
                company_id=deal.company_id, deal_id=deal.id,
                subscription_id=sub.id if sub else None,
                owner_user_id=_str(args, "owner_user_id", 64)
                or deal.owner_user_id or actor, source="won_deal")
            project.currency = deal.currency
            action = "project.created_from_deal"
            details = {"deal_id": deal.id,
                       "template": template.template_key}
        else:
            start_at = None
            if args.get("start_at"):
                start_at = _parse(proj.InstantiateIn,
                                  {"start_at": args["start_at"]},
                                  "project").start_at
            project = instantiate_template(
                ctx.db, business_id, template,
                name=_str(args, "name", 240), actor_id=actor,
                contact_business_id=_str(
                    args, "contact_business_id", 64),
                company_id=_str(args, "company_id", 64),
                deal_id=_str(args, "deal_id", 64),
                subscription_id=_str(args, "subscription_id", 64),
                owner_user_id=_str(args, "owner_user_id", 64),
                start_at=start_at)
            action = "project.created"
            details = {"template": template.template_key}
        # Template instantiate sets owner member; add extra members +
        # explicit fields the template path accepts.
        for uid_ in p["members"]:
            if not ctx.db.query(ProjectMember).filter_by(
                    project_id=project.id, user_id=uid_).first():
                ctx.db.add(ProjectMember(
                    business_id=business_id, project_id=project.id,
                    user_id=uid_, role="member"))
        if args.get("description") is not None:
            project.description = _str(args, "description", 5000)
        if args.get("due_at"):
            project.due_at = proj.aware(_parse(
                proj.ProjectPatch, {"due_at": args["due_at"]},
                "project").due_at)
        if args.get("status"):
            status = _enum(args, "status", proj.STATUSES)
            project.status = status
        for key in ("budget_minutes", *_PROJECT_MONEY_KEYS):
            if key in args:
                setattr(project, key, _int(args, key, lo=0))
        if args.get("currency"):
            project.currency = _str(args, "currency", 3).upper()
        ctx.db.flush()
        _audit(ctx, business_id, action, "project", project.id,
               details)
        return _project_out(ctx, project, created=True,
                            template_key=template.template_key)
    body = p["body"]
    data = body.model_dump()
    members = data.pop("member_user_ids")
    data["start_at"] = proj.aware(data.get("start_at"))
    data["due_at"] = proj.aware(data.get("due_at"))
    data["currency"] = data["currency"].upper()
    project = Project(business_id=business_id, source="manual",
                      created_by_user_id=actor, **data)
    ctx.db.add(project)
    ctx.db.flush()
    create_stages(ctx.db, project, DEFAULT_STAGES)
    owner_id = body.owner_user_id or actor
    for uid_ in dict.fromkeys([owner_id] + members):
        if uid_:
            ctx.db.add(ProjectMember(
                business_id=business_id, project_id=project.id,
                user_id=uid_,
                role="owner" if uid_ == owner_id else "member"))
    ctx.db.flush()
    _audit(ctx, business_id, "project.created", "project", project.id)
    return _project_out(ctx, project, created=True)


def _project_update_parse(ctx, args):
    project_id = _str(args, "project_id", 64, required=True)
    business_id, project = _resolve(ctx, Project, project_id,
                                    "Project")
    _check_project_money(ctx, business_id, args)
    for key in ("budget_minutes", *_PROJECT_MONEY_KEYS):
        if key in args and args[key] is not None:
            _int(args, key, lo=0)
    body = _parse(proj.ProjectPatch, _pick(args, (
        "name", "description", "status", "color", "owner_user_id",
        "member_user_ids", "contact_business_id", "company_id",
        "deal_id", "subscription_id", "start_at", "due_at",
        "budget_minutes", "budget_amount_minor", "hourly_rate_minor",
        "cost_rate_minor", "currency")), "project update")
    data = body.model_dump(exclude_unset=True)
    members = data.pop("member_user_ids", None)
    if members is not None:
        members = _str_list(args, "member_user_ids") or []
    if data.get("status") and data["status"] not in proj.STATUSES:
        raise _bad(f"status must be one of {sorted(proj.STATUSES)}")
    proj.check_links(ctx.db, business_id,
                     {k: v for k, v in data.items() if v})
    proj.check_member(ctx.db, business_id, data.get("owner_user_id"))
    for uid_ in members or []:
        proj.check_member(ctx.db, business_id, uid_)
    return business_id, project, data, members


def _project_update_preview(ctx, args):
    business_id, project, data, members = \
        _project_update_parse(ctx, args)
    return {"business_id": business_id, "action": "update_project",
            "project_id": project.id, "name": project.name,
            "from_status": project.status,
            "changed_fields": sorted(data) +
            (["member_user_ids"] if members is not None else [])}


def _project_update(ctx, args):
    business_id, project, data, members = \
        _project_update_parse(ctx, args)
    for field, value in data.items():
        if field in ("start_at", "due_at"):
            value = proj.aware(value)
        if field == "currency" and value:
            value = value.upper()
        setattr(project, field, value)
    if members is not None:
        ctx.db.query(ProjectMember).filter_by(
            project_id=project.id).delete()
        for uid_ in dict.fromkeys(members):
            ctx.db.add(ProjectMember(
                business_id=business_id, project_id=project.id,
                user_id=uid_,
                role="owner" if uid_ == project.owner_user_id
                else "member"))
    ctx.db.flush()
    _audit(ctx, business_id, "project.updated", "project", project.id,
           {"fields": sorted(data)})
    return _project_out(ctx, project, updated=True)


# ================================================================ tasks
_TASK_FIELDS = {
    "title": _s("Task title (also the calendar event title)."),
    "description": _s("Description."),
    "project_id": _s("Project id."),
    "stage_id": _s("Project stage id."),
    "parent_task_id": _s("Parent task id (subtask)."),
    "contact_business_id": _s("Contact-business id."),
    "company_id": _s("Company id."),
    "deal_id": _s("Deal id."),
    "conversation_id": _s("Conversation id."),
    "status": _s("open|in_progress|done|cancelled."),
    "priority": _s("low|normal|high|urgent."),
    "start_at": _s("Start datetime (ISO) - calendar event start."),
    "due_at": _s("Due datetime (ISO) - shows in crm_calendar."),
    "estimate_minutes": _i("Estimate minutes."),
    "labels": _arr("Labels (max 20)."),
    "custom_fields": _obj("Custom fields (scalar values)."),
    "recurring_rule": _obj("Recurrence {freq: daily|weekly|monthly, "
                           "interval}."),
    "assignee_ids": _arr("Assignee user ids (members; replace on "
                         "update)."),
    "checklist": _arr("Checklist item titles to add."),
}
_TASK_KEYS = tuple(_TASK_FIELDS)


def _task_out(ctx, task, **extra):
    item = _strip(proj.task_dict(ctx.db, task, detail=True),
                  "comments", "attachments")
    return {"business_id": task.business_id, "task": item, **extra}


def _task_create_parse(ctx, args):
    # Business: explicit/only, else from project/parent task.
    business_id = None
    if ctx.business_id or len(ctx.business_ids) == 1:
        business_id = _bid(ctx)
    elif args.get("project_id"):
        business_id, _p = _resolve(ctx, Project, args["project_id"],
                                   "Project")
    elif args.get("parent_task_id"):
        business_id, _t = _resolve(ctx, Task, args["parent_task_id"],
                                   "Task")
    else:
        business_id = _bid(ctx)
    _str(args, "title", 300, required=True)
    if "estimate_minutes" in args:
        _int(args, "estimate_minutes", lo=0, hi=1_000_000)
    body = _parse(proj.TaskIn, _pick(args, (
        "title", "description", "project_id", "stage_id",
        "parent_task_id", "contact_business_id", "company_id",
        "deal_id", "conversation_id", "status", "priority",
        "start_at", "due_at", "estimate_minutes", "labels",
        "custom_fields", "recurring_rule", "assignee_ids")), "task")
    data = body.model_dump()
    if data.get("parent_task_id"):
        parent = proj.get_task(ctx.db, business_id,
                               data["parent_task_id"])
        for key in ("project_id", "stage_id", "contact_business_id",
                    "company_id", "deal_id"):
            data[key] = data.get(key) or getattr(parent, key)
    proj.validate_task_fields(data)
    proj._validate_task_links(ctx.db, business_id, data)
    checklist = _str_list(args, "checklist", max_items=100) or []
    if any(len(c) > 300 for c in checklist):
        raise _bad("checklist items must be at most 300 chars")
    return business_id, data, checklist


def _task_create_preview(ctx, args):
    business_id, data, checklist = _task_create_parse(ctx, args)
    return {"business_id": business_id, "action": "create_task",
            "title": data["title"], "project_id": data["project_id"],
            "due_at": proj.iso(data["due_at"]),
            "assignee_ids": data["assignee_ids"],
            "checklist_count": len(checklist),
            "calendar_note": "A task with due_at/start_at is the "
                             "calendar event (crm_calendar)."}


def _task_create(ctx, args):
    business_id, data, checklist = _task_create_parse(ctx, args)
    task = create_task_record(ctx.db, business_id,
                              actor_id=_actor(ctx), source="manual",
                              **data)
    if task.status == "done":
        task.completed_at = proj.now()
        task.completed_by_user_id = _actor(ctx)
    for idx, title in enumerate(checklist):
        ctx.db.add(TaskChecklistItem(
            business_id=business_id, task_id=task.id, title=title,
            sort_order=idx))
    ctx.db.flush()
    _audit(ctx, business_id, "task.created", "task", task.id)
    return _task_out(ctx, task, created=True)


def _task_update_parse(ctx, args):
    task_id = _str(args, "task_id", 64, required=True)
    business_id, task = _resolve(ctx, Task, task_id, "Task")
    action = _enum(args, "action",
                   {"update", "complete", "reopen", "move", "assign",
                    "comment", "add_checklist", "delete"},
                   default="update")
    if "estimate_minutes" in args and args["estimate_minutes"] \
            is not None:
        _int(args, "estimate_minutes", lo=0, hi=1_000_000)
    body = _parse(proj.TaskPatch, _pick(args, (
        "title", "description", "project_id", "stage_id",
        "contact_business_id", "company_id", "deal_id",
        "conversation_id", "status", "priority", "start_at",
        "due_at", "estimate_minutes", "labels", "custom_fields",
        "recurring_rule", "assignee_ids", "sort_order")),
        "task update")
    data = body.model_dump(exclude_unset=True)
    if action == "complete":
        data["status"] = "done"
    elif action == "reopen":
        data["status"] = "open"
    elif action == "assign":
        if "assignee_ids" not in args:
            raise _bad("assign requires assignee_ids")
    elif action == "move":
        if not args.get("stage_id"):
            raise _bad("move requires stage_id")
    elif action == "comment":
        _str(args, "comment", 5000, required=True)
    elif action == "add_checklist":
        if not (_str_list(args, "checklist", max_items=100) or []):
            raise _bad("add_checklist requires checklist titles")
    proj.validate_task_fields(data)
    merged = {"project_id": data.get("project_id", task.project_id),
              "stage_id": data.get("stage_id", task.stage_id),
              "contact_business_id": data.get(
                  "contact_business_id", task.contact_business_id),
              "company_id": data.get("company_id", task.company_id),
              "deal_id": data.get("deal_id", task.deal_id),
              "conversation_id": data.get("conversation_id",
                                          task.conversation_id),
              "assignee_ids": data.get("assignee_ids") or []}
    # Move to a stage of another project adopts that project (REST).
    stage = None
    if data.get("stage_id"):
        stage = (ctx.db.query(ProjectStage)
                 .filter_by(id=data["stage_id"],
                            business_id=business_id).first())
        if not stage:
            raise _bad("stage_id not found in this business")
        if action == "move" and not merged["project_id"]:
            merged["project_id"] = stage.project_id
            data["project_id"] = stage.project_id
    proj._validate_task_links(ctx.db, business_id, merged)
    checklist = _str_list(args, "checklist", max_items=100) or []
    if any(len(c) > 300 for c in checklist):
        raise _bad("checklist items must be at most 300 chars")
    mentioned = _str_list(args, "mentioned_user_ids") or []
    return {"business_id": business_id, "task": task,
            "action": action, "data": data, "stage": stage,
            "checklist": checklist, "mentioned": mentioned}


def _task_update_preview(ctx, args):
    p = _task_update_parse(ctx, args)
    task = p["task"]
    return {"business_id": p["business_id"], "action": p["action"],
            "task_id": task.id, "title": task.title,
            "from_status": task.status,
            "to_status": p["data"].get("status", task.status),
            "changed_fields": sorted(p["data"]),
            "checklist_count": len(p["checklist"]),
            "soft_delete": p["action"] == "delete"}


def _task_update(ctx, args):
    p = _task_update_parse(ctx, args)
    business_id, task, action, data = p["business_id"], p["task"], \
        p["action"], dict(p["data"])
    actor = _actor(ctx)
    if action == "delete":
        task.deleted_at = proj.now()
        ctx.db.flush()
        _audit(ctx, business_id, "task.deleted", "task", task.id)
        return {"business_id": business_id, "deleted": True,
                "soft_delete": True, "task_id": task.id,
                "title": task.title}
    assignees = data.pop("assignee_ids", None)
    if assignees is not None:
        assignees = _str_list(args, "assignee_ids") or []
    was_done = task.status == "done"
    for field, value in data.items():
        if field in ("start_at", "due_at"):
            value = proj.aware(value)
            if field == "due_at" and value != proj.aware(task.due_at):
                task.overdue_notified_at = None
        elif field == "labels":
            value = json.dumps(value or [])
        elif field == "custom_fields":
            value = json.dumps(value or {})
        elif field == "recurring_rule":
            value = json.dumps(value) if value else None
        setattr(task, field, value)
    # Moving into/out of a done stage completes/reopens (REST move).
    stage = p["stage"]
    if action == "move" and stage is not None \
            and "status" not in data:
        if stage.is_done and task.status != "done":
            task.status = "done"
        elif not stage.is_done and task.status == "done":
            task.status = "open"
    if assignees is not None:
        old = {a.user_id for a in ctx.db.query(TaskAssignee)
               .filter_by(task_id=task.id).all()}
        ctx.db.query(TaskAssignee).filter_by(task_id=task.id).delete()
        for uid_ in dict.fromkeys(assignees):
            ctx.db.add(TaskAssignee(business_id=business_id,
                                    task_id=task.id, user_id=uid_))
            if uid_ not in old and uid_ != actor:
                notify(ctx.db, business_id, uid_, "task_assigned",
                       f"Task assigned: {task.title}",
                       entity_id=task.id)
    spawned = None
    if task.status == "done" and not was_done:
        task.completed_at = proj.now()
        task.completed_by_user_id = actor
        if action == "complete" and task.project_id \
                and not data.get("stage_id"):
            done_stage = (ctx.db.query(ProjectStage)
                          .filter_by(project_id=task.project_id,
                                     is_done=True)
                          .order_by(ProjectStage.sort_order).first())
            if done_stage:
                task.stage_id = done_stage.id
        spawned = spawn_recurring(ctx.db, task, actor_id=actor)
    elif task.status != "done":
        task.completed_at = None
        task.completed_by_user_id = None
    comment_out = None
    if action == "comment" or args.get("comment"):
        body_text = _str(args, "comment", 5000, required=True)
        mentions = parse_mentions(ctx.db, business_id, body_text,
                                  p["mentioned"])
        comment = TaskComment(
            business_id=business_id, task_id=task.id,
            author_user_id=actor, body=body_text,
            mentioned_user_ids=json.dumps(mentions))
        ctx.db.add(comment)
        ctx.db.flush()
        for uid_ in mentions:
            if uid_ != actor:
                notify(ctx.db, business_id, uid_, "task_mention",
                       f"Mentioned on task: {task.title}",
                       body=body_text[:300], entity_id=task.id)
        comment_out = {"id": comment.id,
                       "author_user_id": actor,
                       "mentioned_user_ids": mentions,
                       "created_at": proj.iso(comment.created_at)}
    if p["checklist"]:
        count = ctx.db.query(TaskChecklistItem).filter_by(
            task_id=task.id).count()
        for idx, title in enumerate(p["checklist"]):
            ctx.db.add(TaskChecklistItem(
                business_id=business_id, task_id=task.id, title=title,
                sort_order=count + idx))
    ctx.db.flush()
    _audit(ctx, business_id, "task.updated", "task", task.id,
           {"action": action, "fields": sorted(data)})
    return _task_out(ctx, task, updated=True, action=action,
                     recurring_spawned_task_id=spawned.id
                     if spawned else None, comment=comment_out)


# ================================================================ time
_TIME_FIELDS = {
    "action": _s("log|start_timer|stop_timer (default log)."),
    "task_id": _s("Task id."),
    "project_id": _s("Project id."),
    "minutes": _i("Manual entry length in minutes."),
    "started_at": _s("Entry start (ISO, with ended_at)."),
    "ended_at": _s("Entry end (ISO)."),
    "billable": _b("Billable (default true)."),
    "hourly_rate_minor": _i("Hourly rate snapshot (finance.view). "
                            + _MONEY),
    "cost_rate_minor": _i("Cost rate snapshot (finance.view). "
                          + _MONEY),
    "currency": _s("Currency code (3 letters)."),
    "notes": _s("Notes."),
}


def _time_parse(ctx, args):
    action = _enum(args, "action", {"log", "start_timer", "stop_timer"},
                   default="log")
    business_id = None
    if ctx.business_id or len(ctx.business_ids) == 1:
        business_id = _bid(ctx)
    elif args.get("task_id"):
        business_id, _t = _resolve(ctx, Task, args["task_id"], "Task")
    elif args.get("project_id"):
        business_id, _p = _resolve(ctx, Project, args["project_id"],
                                   "Project")
    else:
        business_id = _bid(ctx)
    if any(args.get(k) for k in ("hourly_rate_minor",
                                 "cost_rate_minor")) and \
            not _can(ctx, business_id, "finance.view"):
        raise ToolError(
            "forbidden_permission",
            "Setting time-entry rates requires finance.view",
            status=403)
    for key in ("minutes", "hourly_rate_minor", "cost_rate_minor"):
        if key in args and args[key] is not None:
            _int(args, key, lo=0)
    body = _parse(proj.TimeIn, _pick(args, (
        "task_id", "project_id", "minutes", "started_at", "ended_at",
        "billable", "hourly_rate_minor", "cost_rate_minor",
        "currency", "notes")), "time entry")
    running = (ctx.db.query(TimeEntry)
               .filter_by(user_id=_actor(ctx), ended_at=None)
               .filter(TimeEntry.deleted_at.is_(None)).first())
    if action == "start_timer" and running:
        raise _bad("A timer is already running for this user",
                   status=409)
    if action == "stop_timer":
        entry = (ctx.db.query(TimeEntry)
                 .filter_by(business_id=business_id,
                            user_id=_actor(ctx), ended_at=None)
                 .filter(TimeEntry.deleted_at.is_(None)).first())
        if not entry:
            raise _not_found("Running timer")
        return {"action": action, "business_id": business_id,
                "body": body, "entry": entry}
    hourly, cost, currency, project_id = proj._rates(
        ctx.db, business_id, body.task_id, body.project_id,
        (body.hourly_rate_minor, body.cost_rate_minor, body.currency))
    plan = {"hourly": hourly, "cost": cost, "currency": currency,
            "project_id": project_id}
    if action == "log":
        if body.minutes:
            if body.minutes < 1:
                raise _bad("minutes must be >= 1")
            ended = proj.aware(body.ended_at) or proj.now()
            started = ended - timedelta(minutes=body.minutes)
            duration = body.minutes * 60
        elif body.started_at and body.ended_at:
            started, ended = proj.aware(body.started_at), \
                proj.aware(body.ended_at)
            duration = int((ended - started).total_seconds())
            if duration <= 0:
                raise _bad("ended_at must be after started_at")
        else:
            raise _bad("Provide minutes or started_at + ended_at")
        plan.update(started=started, ended=ended, duration=duration)
    return {"action": action, "business_id": business_id,
            "body": body, "plan": plan, "running": running}


def _time_out(ctx, entry, **extra):
    item = proj.time_dict(ctx.db, entry)
    if not _can(ctx, entry.business_id, "finance.view"):
        item = _strip(item, "hourly_rate_minor", "cost_rate_minor")
        item["finance_access"] = False
    else:
        item["finance_access"] = True
    return {"business_id": entry.business_id, "time_entry": item,
            **extra}


def _time_preview(ctx, args):
    p = _time_parse(ctx, args)
    out = {"business_id": p["business_id"], "action": p["action"],
           "task_id": p["body"].task_id,
           "project_id": p["plan"]["project_id"]
           if "plan" in p else p["entry"].project_id}
    if p["action"] == "log":
        out.update(duration_seconds=p["plan"]["duration"],
                   minutes=p["plan"]["duration"] // 60,
                   billable=p["body"].billable)
    if p["action"] == "stop_timer":
        out["time_entry_id"] = p["entry"].id
    return out


def _log_time(ctx, args):
    p = _time_parse(ctx, args)
    business_id, body, action = p["business_id"], p["body"], \
        p["action"]
    if action == "stop_timer":
        entry = p["entry"]
        entry.ended_at = proj.now()
        entry.duration_seconds = max(
            1, int((entry.ended_at
                    - proj.aware(entry.started_at)).total_seconds()))
        ctx.db.flush()
        _audit(ctx, business_id, "time.stopped", "time_entry",
               entry.id, {"duration_seconds": entry.duration_seconds})
        return _time_out(ctx, entry, action=action, stopped=True)
    plan = p["plan"]
    if action == "start_timer":
        entry = TimeEntry(
            business_id=business_id, task_id=body.task_id,
            project_id=plan["project_id"], user_id=_actor(ctx),
            started_at=proj.now(), ended_at=None, duration_seconds=0,
            billable=body.billable,
            hourly_rate_minor=plan["hourly"],
            cost_rate_minor=plan["cost"], currency=plan["currency"],
            notes=body.notes, source="timer")
    else:
        entry = TimeEntry(
            business_id=business_id, task_id=body.task_id,
            project_id=plan["project_id"], user_id=_actor(ctx),
            started_at=plan["started"], ended_at=plan["ended"],
            duration_seconds=plan["duration"], billable=body.billable,
            hourly_rate_minor=plan["hourly"],
            cost_rate_minor=plan["cost"], currency=plan["currency"],
            notes=body.notes, source="manual")
    ctx.db.add(entry)
    ctx.db.flush()
    _audit(ctx, business_id,
           "time.started" if action == "start_timer" else "time.logged",
           "time_entry", entry.id,
           {"duration_seconds": entry.duration_seconds})
    return _time_out(ctx, entry, action=action, created=True)


# ================================================================ booking
_BOOKING_FIELDS = {
    "action": _s("create|update|delete."),
    "booking_page_id": _s("Booking page id (update/delete)."),
    "title": _s("Page title."),
    "slug": _s("Public slug (unique, lowercase/hyphens)."),
    "description": _s("Description."),
    "duration_minutes": _i("Meeting length minutes (5-480)."),
    "buffer_minutes": _i("Buffer minutes (0-240)."),
    "timezone": _s("IANA timezone."),
    "availability": _arr(
        "Windows [{weekday:0-6 (Mon=0), start:'HH:MM', end:'HH:MM'}].",
        {"type": "object"}),
    "pipeline_id": _s("Pipeline for created deals."),
    "stage_id": _s("Stage for created deals."),
    "create_deal": _b("Create a deal per booking (default true)."),
    "is_active": _b("Page active (default true)."),
}
_BOOKING_KEYS = ("title", "slug", "description", "duration_minutes",
                 "buffer_minutes", "timezone", "availability",
                 "pipeline_id", "stage_id", "create_deal", "is_active")


def _booking_parse(ctx, args):
    action = _enum(args, "action", {"create", "update", "delete"},
                   required=True)
    page = None
    if action == "create":
        business_id = _bid(ctx)
        _str(args, "title", 200, required=True)
        _str(args, "slug", 120, required=True)
        merged = {}
    else:
        page_id = _str(args, "booking_page_id", 64, required=True)
        business_id, page = _resolve(ctx, BookingPage, page_id,
                                     "Booking page")
        merged = {"title": page.title, "slug": page.slug,
                  "description": page.description,
                  "duration_minutes": page.duration_minutes,
                  "buffer_minutes": page.buffer_minutes,
                  "timezone": page.timezone,
                  "availability": json.loads(page.availability
                                             or "[]"),
                  "pipeline_id": page.pipeline_id,
                  "stage_id": page.stage_id,
                  "create_deal": page.create_deal,
                  "is_active": page.is_active}
    if action == "delete":
        upcoming = (ctx.db.query(Booking)
                    .filter_by(booking_page_id=page.id,
                               status="booked")
                    .filter(Booking.starts_at >=
                            datetime.now(timezone.utc)).count())
        return {"action": action, "business_id": business_id,
                "page": page, "upcoming_bookings": upcoming}
    for key in ("duration_minutes", "buffer_minutes"):
        if key in args and args[key] is not None:
            _int(args, key, lo=0)
    merged.update(_pick(args, _BOOKING_KEYS))
    body = _parse(BookingPageIn, merged, "booking page")
    validate_booking_page(ctx.db, business_id, body)
    clash = ctx.db.query(BookingPage).filter_by(slug=body.slug).first()
    if clash and (page is None or clash.id != page.id):
        raise _bad("Booking slug already taken", status=409)
    return {"action": action, "business_id": business_id,
            "page": page, "body": body}


def _booking_preview(ctx, args):
    p = _booking_parse(ctx, args)
    out = {"business_id": p["business_id"], "action": p["action"]}
    if p["action"] == "delete":
        out.update(booking_page_id=p["page"].id, slug=p["page"].slug,
                   upcoming_bookings=p["upcoming_bookings"],
                   soft_delete=True,
                   note="Page deactivates; existing bookings are "
                        "kept, the public link stops working.")
    else:
        body = p["body"]
        out.update(title=body.title, slug=body.slug,
                   url=f"/book/{body.slug}",
                   duration_minutes=body.duration_minutes,
                   buffer_minutes=body.buffer_minutes,
                   timezone=body.timezone,
                   availability=body.availability,
                   is_active=body.is_active,
                   slug_changed=bool(p["page"]
                                     and p["page"].slug != body.slug))
        if out["slug_changed"]:
            out["note"] = ("Slug change breaks the old public link "
                           f"/book/{p['page'].slug}.")
    return out


def _booking_manage(ctx, args):
    p = _booking_parse(ctx, args)
    business_id, action = p["business_id"], p["action"]
    if action == "delete":
        page = p["page"]
        page.deleted_at = datetime.now(timezone.utc)
        page.is_active = False
        ctx.db.flush()
        _audit(ctx, business_id, "booking_page.deleted",
               "booking_page", page.id, {"slug": page.slug})
        return {"business_id": business_id, "deleted": True,
                "soft_delete": True, "booking_page_id": page.id,
                "slug": page.slug,
                "upcoming_bookings": p["upcoming_bookings"]}
    body = p["body"]
    if action == "create":
        page = BookingPage(
            business_id=business_id, owner_user_id=_actor(ctx),
            availability=json.dumps(body.availability),
            **body.model_dump(exclude={"availability"}))
        ctx.db.add(page)
        ctx.db.flush()
        _audit(ctx, business_id, "booking_page.created",
               "booking_page", page.id, {"slug": page.slug})
        return {"business_id": business_id, "created": True,
                "booking_page": booking_page_dict(page)}
    page = p["page"]
    for key, value in body.model_dump(
            exclude={"availability"}).items():
        setattr(page, key, value)
    page.availability = json.dumps(body.availability)
    ctx.db.flush()
    _audit(ctx, business_id, "booking_page.updated", "booking_page",
           page.id, {"slug": page.slug})
    return {"business_id": business_id, "updated": True,
            "booking_page": booking_page_dict(page)}


# ================================================================ register
_reg("crm_create_ledger_entry", "finance", "finance.edit", "confirm",
     "Create an income/expense ledger entry (expense = record an "
     "expense, optionally linked to a project). Confirm preview shows "
     "the signed integer minor-unit amount + currency; idempotency "
     "key required (server generates when omitted).",
     _LEDGER_FIELDS, _ledger_create, preview=_ledger_create_preview,
     required=("entry_type", "date", "amount_minor"), money=True)
_reg("crm_update_ledger_entry", "finance", "finance.edit", "confirm",
     "Edit a ledger entry by record_type+record_id. Automatic "
     "payments are annotation-only (category/account/description); "
     "core-field changes are rejected. entry_type never changes.",
     {"record_type": _s("payment|expense."),
      "record_id": _s("Record id."), **_LEDGER_FIELDS},
     _ledger_update, preview=_ledger_update_preview,
     required=("record_type", "record_id"), money=True)
_reg("crm_delete_ledger_entry", "finance", "finance.edit", "confirm",
     "Soft-delete a manual ledger entry (confirm; automatic payments "
     "cannot be deleted).",
     {"record_type": _s("payment|expense."),
      "record_id": _s("Record id.")},
     _ledger_delete, preview=_ledger_delete_preview,
     required=("record_type", "record_id"), money=True)
_reg("crm_bulk_ledger", "finance", "finance.edit", "confirm",
     "Atomic bulk ledger create/update/delete in one business "
     "(all-or-nothing, per-row errors, dry-run preview exact). Ops: "
     "{client_id, ...ledger fields} / {client_id, record_type, "
     "record_id, ...fields} / {client_id, record_type, record_id}. "
     "Bulk rate limit 2/min.",
     {"creates": _arr("Create ops.", {"type": "object"}),
      "updates": _arr("Update ops.", {"type": "object"}),
      "deletes": _arr("Delete ops.", {"type": "object"})},
     _bulk_apply, preview=_bulk_preview, money=True, bulk=True)
_reg("crm_import_ledger", "finance", "finance.edit", "confirm",
     "Execute a ledger CSV/XLSX import into one business (confirm; "
     "preview first with crm_import_ledger_preview). Duplicates "
     "skipped by default; per-row outcomes; idempotent replay "
     "imports nothing twice. Bulk rate limit 2/min.",
     {"filename": _s("File name (extension selects parser)."),
      "content_text": _s("CSV file content as text."),
      "content_base64": _s("CSV/XLSX file content, base64."),
      "mapping": _obj("Optional field -> header/index map."),
      "default_currency": _s("Currency when the file has none (HUF)."),
      "skip_duplicates": _b("Skip duplicate rows (default true).")},
     _import_apply, preview=_import_preview, money=True, bulk=True)
_reg("crm_manage_subscription", "finance", "finance.edit", "confirm",
     "Create/update/pause/resume/cancel/change-plan a subscription "
     "(confirm; preview shows exact MRR before/after/delta in minor "
     "units). Product price is snapshotted.",
     _SUB_FIELDS, _sub_manage, preview=_sub_preview,
     required=("action",), money=True)
_reg("crm_manage_invoice", "finance", "finance.edit", "confirm",
     "Create/update/send/mark-paid/void an invoice (confirm; totals "
     "in integer minor units, line prices snapshotted). Send marks "
     "sent only (no email faked); mark_paid records a real succeeded "
     "payment for the balance (or amount_minor).",
     _INVOICE_FIELDS, _invoice_manage, preview=_invoice_preview,
     required=("action",), money=True)
_reg("crm_record_payment", "finance", "finance.edit", "confirm",
     "Record a payment against an invoice/subscription/contact "
     "(confirm; idempotent - replay and external_id never "
     "double-count revenue). Invoice balance/currency enforced; "
     "failed subscription payment marks it past_due, recovery "
     "reactivates.",
     _PAYMENT_FIELDS, _record_payment, preview=_payment_preview,
     required=("amount_minor",), money=True)
_reg("crm_create_project", "projects", "projects.edit", "auto",
     "Create a project blank, from a template (template_id/"
     "template_key), or from a won deal (from_deal + deal_id). Link "
     "contact/company/deal/subscription; money fields need "
     "finance.view.",
     _PROJECT_FIELDS, _project_create,
     preview=_project_create_preview)
_reg("crm_update_project", "projects", "projects.edit", "auto",
     "Update a project: status/owner/members/budget/dates/links. "
     "Money fields need finance.view and are stripped without it.",
     {"project_id": _s("Project id."), **{
         k: v for k, v in _PROJECT_FIELDS.items()
         if k not in ("template_id", "template_key", "from_deal")}},
     _project_update, preview=_project_update_preview,
     required=("project_id",))
_reg("crm_create_task", "projects", "projects.edit", "auto",
     "Create a task (assignees/due/checklist/links/recurrence). A "
     "task with start_at/due_at is the calendar event - it appears "
     "in crm_calendar (the CRM has no separate calendar entity).",
     _TASK_FIELDS, _task_create, preview=_task_create_preview,
     required=("title",))
_reg("crm_update_task", "projects", "projects.edit", "auto",
     "Update a task, or action=complete|reopen|move (stage_id; done "
     "stage completes)|assign (assignee_ids)|comment|add_checklist|"
     "delete (soft). Completing a recurring task spawns the next "
     "occurrence once.",
     {"task_id": _s("Task id."),
      "action": _s("update|complete|reopen|move|assign|comment|"
                   "add_checklist|delete."),
      "comment": _s("Comment body (action=comment)."),
      "mentioned_user_ids": _arr("Mentioned member user ids."),
      "sort_order": _i("Board sort order."),
      **_TASK_FIELDS},
     _task_update, preview=_task_update_preview,
     required=("task_id",))
_reg("crm_log_time", "projects", "projects.edit", "auto",
     "Log manual time (minutes or started_at+ended_at) or "
     "start/stop the caller's timer (one running timer per user, "
     "across businesses). Rates snapshot from the project; setting "
     "rates needs finance.view.",
     _TIME_FIELDS, _log_time, preview=_time_preview)
_reg("crm_manage_booking_page", "projects", "booking.manage",
     "confirm",
     "Create/update/delete a booking page (confirm; slug unique "
     "globally, slug change breaks the old public link and the "
     "preview says so; availability windows + timezone validated).",
     _BOOKING_FIELDS, _booking_manage, preview=_booking_preview,
     required=("action",))
