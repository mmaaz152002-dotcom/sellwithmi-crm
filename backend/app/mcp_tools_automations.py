"""MCP P4: automations write tools (docs/MCP.md section 3.6,
docs/MCP-PROMPTS.md P4) - 10 tools.

Thin adapter rule: handlers reuse automation_service validation/engine
(validate_automation structural gate for every save,
validate_automation_detailed publish gate with node-pinned errors,
normalize_triggers, evaluate_conditions, enroll/re-entry, templates)
and routers.automations serialize/_validate shapes, so MCP/chatbot
drafts open in the canvas unchanged (steps JSON is the storage format:
branch then_steps/else_steps, wait mode=event with
event_steps/timeout_steps + timeout, goal conditions,
send_email template_id/template_name + subject_override +
sending_account_id, send_custom_email subject/body/design_json +
sending_account_id). Handlers never commit - mcp_service.execute_tool
owns the transaction, confirm/dry-run preview savepoint rollback,
idempotency, toggles, scopes, tiers, rate limits, usage + audit.

Safety: create / create-from-description / clone always land as DRAFT
(never auto-publish; publish is a separate confirm tool and re-runs
publish validation, structured node-pinned errors block it).
Editing the graph/conditions/triggers of a LIVE automation is
pause-first (409), exactly like the canvas autosave rule, so invalid
edits cannot trap a running automation. Enroll is confirm + send rate
class + required idempotency, enforces entry conditions and the
re-entry policy per contact (preview counts exact), and only enrolls
into active automations. Every tool acts on exactly one business;
cross-business references (automation/tag/template/stage/sender/
contact/deal) fail not_found or publish validation. The NL tool uses
the server-side OpenRouter `automation` per-task config (docs/MCP.md
section 9 Q2 resolution); the description is untrusted delimited data
and the generated graph is validated before anything is saved.
"""
import copy
import hashlib
import json
import secrets
import uuid
from pydantic import BaseModel, Field

from . import ai_service
from .audit import audit
from .automation_service import (ACTIONS, CONDITION_FIELDS, TRIGGERS,
                                  _reentry_ok, automation_templates,
                                  automation_triggers, enroll,
                                  evaluate_conditions, normalize_triggers,
                                  validate_automation,
                                  validate_automation_detailed)
from .mcp_registry import ToolContext, ToolError, register_tool
from .models import (Automation, AutomationEnrollment, AutomationRun,
                     ContactBusiness, ContactList, Deal, EmailSequence,
                     EmailTemplate, Pipeline, PipelineStage,
                     SendingAccount, Tag)


def _bad(message, details=None, status=422):
    return ToolError("validation_failed", message, status=status,
                     details=details or {})


def _not_found(label="Automation"):
    return ToolError("not_found", f"{label} not found", status=404)


def _bid(ctx: ToolContext) -> str:
    if ctx.business_id and ctx.business_id in ctx.business_ids:
        return ctx.business_id
    if len(ctx.business_ids) == 1:
        return ctx.business_ids[0]
    raise _bad("business_id is required: these tools act on exactly "
               "one business")


def _actor(ctx):
    return ctx.actor_user_id


def _get(ctx, args):
    """(business_id, automation) scoped to the authorized set; an
    explicit business_id that does not own the automation is
    not_found (isolation, never a leak)."""
    automation_id = _str(args, "automation_id", 64, required=True)
    q = (ctx.db.query(Automation)
         .filter(Automation.id == automation_id,
                 Automation.business_id.in_(ctx.business_ids),
                 Automation.deleted_at.is_(None)))
    automation = q.first()
    if automation is None:
        raise _not_found()
    if ctx.business_id and ctx.business_id != automation.business_id:
        raise _not_found()
    return automation.business_id, automation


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


def _str_list(args, key, max_items=1000):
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


def _json_copy(value, key):
    try:
        raw = json.dumps(value)
    except (TypeError, ValueError):
        raise _bad(f"{key} must be JSON-serializable")
    if len(raw) > 400000:
        raise _bad(f"{key} is too large")
    return json.loads(raw)


def _definition(args, existing=None):
    """Automation definition dict from args merged over `existing`
    (partial update) or from scratch (create). Status is NOT taken
    from args: create/clone/NL force draft, publish/pause own status
    transitions."""
    data = {
        "name": _str(args, "name", 200, required=True),
        "description": _str(args, "description", 2000),
        "trigger_type": _str(args, "trigger_type", 80) or "manual",
        "trigger_config": args.get("trigger_config") or {},
        "triggers": args.get("triggers"),
        "conditions": args.get("conditions") or {},
        "steps": args.get("steps") or [],
        "reentry_policy": _enum(args, "reentry_policy",
                                {"once", "always", "cooldown"},
                                default="always"),
        "cooldown_days": args.get("cooldown_days", 30),
    }
    return _check_definition_shape(data)


def _merged_definition(ctx, automation, args):
    stored_cfg = json.loads(automation.trigger_config or "{}")
    data = {
        "name": automation.name,
        "description": automation.description,
        "trigger_type": automation.trigger_type,
        "trigger_config": {k: v for k, v in stored_cfg.items()
                           if k != "triggers"},
        "triggers": stored_cfg.get("triggers"),
        "conditions": json.loads(automation.conditions or "{}"),
        "steps": json.loads(automation.steps or "[]"),
        "reentry_policy": automation.reentry_policy,
        "cooldown_days": automation.cooldown_days,
    }
    if "name" in args and args["name"] is not None:
        data["name"] = _str(args, "name", 200, required=True)
    if "description" in args:
        data["description"] = _str(args, "description", 2000)
    if args.get("trigger_type") is not None:
        data["trigger_type"] = _str(args, "trigger_type", 80,
                                    required=True)
        if "triggers" not in args:
            data["triggers"] = None
    if args.get("trigger_config") is not None:
        data["trigger_config"] = args["trigger_config"]
        if "triggers" not in args and "trigger_type" not in args:
            data["triggers"] = stored_cfg.get("triggers")
    if "triggers" in args:
        data["triggers"] = args.get("triggers")
    if args.get("conditions") is not None:
        data["conditions"] = args["conditions"]
    if args.get("steps") is not None:
        data["steps"] = args["steps"]
    if args.get("reentry_policy") is not None:
        data["reentry_policy"] = _enum(
            args, "reentry_policy", {"once", "always", "cooldown"},
            required=True)
    if args.get("cooldown_days") is not None:
        data["cooldown_days"] = args["cooldown_days"]
    return _check_definition_shape(data)


def _check_definition_shape(data):
    if not isinstance(data["trigger_config"], dict):
        raise _bad("trigger_config must be an object")
    if data["triggers"] is not None and (
            not isinstance(data["triggers"], list)
            or len(data["triggers"]) > 20
            or any(not isinstance(t, dict) for t in data["triggers"])):
        raise _bad("triggers must be a list of at most 20 objects "
                   "{trigger_type, trigger_config}")
    if not isinstance(data["conditions"], dict):
        raise _bad("conditions must be an object "
                   "{match: all|any, conditions: [], groups: []}")
    if not isinstance(data["steps"], list) or len(data["steps"]) > 200:
        raise _bad("steps must be a list of at most 200 steps")
    cooldown = data["cooldown_days"]
    if not isinstance(cooldown, int) or isinstance(cooldown, bool) \
            or not 0 <= cooldown <= 3650:
        raise _bad("cooldown_days must be an integer 0-3650")
    for key in ("trigger_config", "triggers", "conditions", "steps"):
        if data[key] is not None:
            data[key] = _json_copy(data[key], key)
    return data


def _validation(db, business_id, data):
    """(structural_messages, detailed_errors). Structural errors gate
    every save (drafts included, like the canvas autosave); detailed
    publish errors are returned on drafts and block publish."""
    structural = validate_automation(
        data["trigger_type"], data["trigger_config"], data["conditions"],
        data["steps"], data.get("triggers"))
    detailed = validate_automation_detailed(
        db, business_id, data["trigger_type"], data["trigger_config"],
        data["conditions"], data["steps"], data.get("triggers"))
    return structural, detailed


def _require_structural(db, business_id, data):
    structural, detailed = _validation(db, business_id, data)
    if structural:
        raise _bad("Invalid automation graph: " + "; ".join(structural),
                   {"errors": detailed, "structural_errors": structural})
    return detailed


def _out(db, automation, detailed=None, **extra):
    from .routers.automations import serialize
    out = serialize(db, automation, detail=True)
    if detailed is not None:
        out["validation"] = {"valid": not detailed, "errors": detailed}
    out.update(extra)
    return out


def _apply_definition(ctx, business_id, automation, data, action):
    """Write a validated definition onto `automation` (new or existing).
    Returns the one-time webhook secret when a webhook trigger first
    appears, else None. Caller flushes/audits."""
    primary_type, stored_cfg, trigger_items = normalize_triggers(
        data["trigger_type"], data["trigger_config"], data.get("triggers"))
    automation.business_id = business_id
    automation.name = data["name"]
    automation.description = data.get("description")
    automation.trigger_type = primary_type
    automation.trigger_config = json.dumps(stored_cfg)
    automation.conditions = json.dumps(data["conditions"])
    automation.steps = json.dumps(data["steps"])
    automation.reentry_policy = data["reentry_policy"]
    automation.cooldown_days = data["cooldown_days"]
    secret = None
    if any(t["trigger_type"] == "webhook" for t in trigger_items) \
            and not automation.webhook_secret_hash:
        secret = secrets.token_urlsafe(32)
        automation.webhook_secret_hash = hashlib.sha256(
            secret.encode()).hexdigest()
    return secret


def _pause_first(automation):
    if automation.status == "active":
        raise _bad(
            "Pause the automation before editing its graph, conditions "
            "or triggers (pause-first, same as the canvas), then "
            "publish again.", status=409)


def _graph_changed(automation, data):
    stored_cfg = json.loads(automation.trigger_config or "{}")
    primary_type, stored, _items = normalize_triggers(
        data["trigger_type"], data["trigger_config"], data.get("triggers"))
    return (
        primary_type != automation.trigger_type
        or stored != stored_cfg
        or data["conditions"] != json.loads(automation.conditions or "{}")
        or data["steps"] != json.loads(automation.steps or "[]")
        or data["reentry_policy"] != automation.reentry_policy
        or data["cooldown_days"] != automation.cooldown_days)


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


_STEPS_DESC = (
    "Canvas steps JSON (storage format, opens in the builder unchanged): "
    "[{type, config}]. Types: add_tag/remove_tag (tag_id|tag_name), "
    "add_list/remove_list, update_lifecycle, update_score, assign_owner, "
    "update_custom_field, create_deal, move_deal (stage_id|stage_name), "
    "mark_deal_won/lost, create_next_action, send_email "
    "(template_id|template_name, optional subject_override, optional "
    "sending_account_id - empty = business default sender), "
    "send_custom_email (subject, body_text|body_html|design_json, "
    "optional sending_account_id), enroll_sequence/stop_sequence, "
    "notify, wait ({mode:delay,days,hours} | {mode:until,until} | "
    "{mode:event,event:reply|open|click|tag,timeout_days,event_steps,"
    "timeout_steps}), branch ({conditions,then_steps,else_steps}), "
    "goal ({conditions}), end, webhook ({url}), ai ({action}).")
_CONDITIONS_DESC = (
    "Entry conditions {match: all|any, conditions: [{field, op, value}], "
    "groups: [nested conditions]}. Fields include tag/list/lifecycle/"
    "lead_score/email_status/source/deal_stage/deal_value/stage_id/"
    "pipeline_id/subscription_status/email_activity/product etc.")
_BID = {"business_id": _s(
    "Business id this tool applies to (required when the caller can "
    "access several businesses; never spans businesses). API keys "
    "are bound to one business.")}
_DEF_FIELDS = {
    "name": _s("Automation name."),
    "description": _s("Description."),
    "trigger_type": _s("Primary trigger: " + "|".join(sorted(TRIGGERS))
                       + "."),
    "trigger_config": _obj("Primary trigger config (tag_id/tag_name, "
                           "list_id, stage_id/stage_name, classification, "
                           "days_before, form_id, product_id, ...)."),
    "triggers": _arr("Multi-trigger any-of list "
                     "[{trigger_type, trigger_config}]; first is primary.",
                     {"type": "object"}),
    "conditions": _obj(_CONDITIONS_DESC),
    "steps": _arr(_STEPS_DESC, {"type": "object"}),
    "reentry_policy": _s("once|always|cooldown."),
    "cooldown_days": _i("Cooldown days for reentry_policy=cooldown."),
}
_AUTO_ID = {"automation_id": _s("Automation id in this business.")}


def _reg(name, tier, description, properties, handler, preview=None,
         required=(), send=False):
    register_tool(
        name=name, group="automations", read_write="write",
        scope="automations.edit", approval_tier=tier, tier_floor=tier,
        default_enabled=True, description=description,
        input_schema={"type": "object",
                      "properties": {**_BID, **properties},
                      "required": list(required),
                      "additionalProperties": False},
        handler=handler, preview_handler=preview,
        rate_class_override="send" if send else None,
        require_idempotency=send)


# ------------------------------------------------------------ create
def _create_preview(ctx, args):
    business_id = _bid(ctx)
    data = _definition(args)
    detailed = _require_structural(ctx.db, business_id, data)
    return {"business_id": business_id, "name": data["name"],
            "status": "draft", "draft_only": True,
            "trigger_type": data["trigger_type"],
            "triggers": normalize_triggers(
                data["trigger_type"], data["trigger_config"],
                data.get("triggers"))[2],
            "step_count": len(data["steps"]),
            "validation": {"valid": not detailed, "errors": detailed}}


def _create_automation(ctx, args):
    business_id = _bid(ctx)
    if args.get("status") not in (None, "draft"):
        raise _bad("crm_create_automation always creates a draft; use "
                   "crm_publish_automation (confirm) to activate.")
    data = _definition(args)
    detailed = _require_structural(ctx.db, business_id, data)
    automation = Automation(status="draft", source="mcp",
                            created_by_user_id=_actor(ctx))
    secret = _apply_definition(ctx, business_id, automation, data,
                               "create")
    ctx.db.add(automation)
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.create", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source, "draft": True})
    ctx.db.flush()
    out = _out(ctx.db, automation, detailed, created=True,
               draft_only=True)
    if secret:
        out["webhook_secret"] = secret  # shown once, like REST create
    return out


# ------------------------------------------------- create from description
class _GeneratedAutomation(BaseModel):
    name: str = Field(default="Untitled automation", max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    trigger_type: str = "manual"
    trigger_config: dict = {}
    triggers: list[dict] | None = None
    conditions: dict = {}
    steps: list[dict] = []
    reentry_policy: str = "always"
    cooldown_days: int = 30


def _business_refs(db, business_id):
    """Real ids/names the model may reference (capped); anything else it
    invents fails publish validation on the saved draft."""
    def rows(model, *cols, **filters):
        q = db.query(model).filter_by(business_id=business_id, **filters)
        return [{c: getattr(r, c) for c in cols}
                for r in q.order_by(model.name).limit(50).all()]
    stages = (db.query(PipelineStage)
              .filter_by(business_id=business_id)
              .order_by(PipelineStage.sort_order).limit(100).all())
    return {
        "tags": rows(Tag, "id", "name"),
        "lists": rows(ContactList, "id", "name"),
        "shared_email_templates": [
            {"id": t.id, "name": t.name} for t in db.query(EmailTemplate)
            .filter_by(business_id=business_id, visibility="shared")
            .filter(EmailTemplate.deleted_at.is_(None))
            .order_by(EmailTemplate.name).limit(50).all()],
        "sequences": [
            {"id": s.id, "name": s.name, "status": s.status}
            for s in db.query(EmailSequence)
            .filter_by(business_id=business_id)
            .filter(EmailSequence.deleted_at.is_(None))
            .order_by(EmailSequence.name).limit(50).all()],
        "pipelines": rows(Pipeline, "id", "name"),
        "stages": [{"id": s.id, "name": s.name,
                    "pipeline_id": s.pipeline_id} for s in stages],
        "sending_accounts": [
            {"sending_account_id": a.id, "name": a.name,
             "from_email": a.from_email}
            for a in db.query(SendingAccount)
            .filter_by(business_id=business_id)
            .order_by(SendingAccount.name).limit(50).all()],
    }


def _nl_parse(ctx, args):
    business_id = _bid(ctx)
    description = _str(args, "description", 4000, required=True)
    name = _str(args, "name", 200)
    return business_id, description, name


def _nl_preview(ctx, args):
    business_id, description, name = _nl_parse(ctx, args)
    return {"business_id": business_id, "description": description,
            "name": name, "status": "draft", "draft_only": True,
            "never_auto_publishes": True,
            "ai_task": "automation",
            "ai_configured": ai_service.ai_configured_for(
                ctx.db, business_id),
            "note": "On confirm the server generates the graph with the "
                    "automation LLM task, validates it, and saves a "
                    "DRAFT only; publish stays a separate confirmed "
                    "step after validate/simulate."}


def _create_from_description(ctx, args):
    business_id, description, name = _nl_parse(ctx, args)
    prompt = (
        "Design ONE CRM automation as JSON matching the schema. The "
        "result is saved as a DRAFT for human review and is never "
        "published automatically.\n"
        f"Allowed trigger_type values: {sorted(TRIGGERS)}.\n"
        f"Allowed step types: {sorted(ACTIONS)}.\n"
        f"Allowed condition fields: {sorted(CONDITION_FIELDS)}; "
        "conditions shape {match: all|any, conditions: [{field, op, "
        "value}], groups: []}; ops eq|ne|gt|gte|lt|lte|contains|in|"
        "exists|not_exists.\n"
        "Steps shape [{type, config}]. Branch: config {conditions, "
        "then_steps, else_steps} with at least one condition and one "
        "non-empty column. Wait-for-event: {type: wait, config: {mode: "
        "event, event: reply|open|click|tag, timeout_days, "
        "event_steps, timeout_steps}} - a timeout is mandatory. Delay "
        "wait: {mode: delay, days, hours}. Goal: {type: goal, config: "
        "{conditions}} with at least one condition. send_email config: "
        "{template_id or template_name, subject_override optional, "
        "sending_account_id optional}. send_custom_email config: "
        "{subject, body_text, sending_account_id optional}. Only "
        "reference ids/names from business_refs below; if a needed "
        "template/tag/stage does not exist there, use a descriptive "
        "name (tag_name/stage_name/template_name) so publish "
        "validation can flag it, never invent an id. Keep it as "
        "small as the description allows; do not add a webhook step "
        "unless asked.\n"
        f"business_refs: {json.dumps(_business_refs(ctx.db, business_id))}\n"
        + ai_service.untrusted("automation description", description))
    try:
        generated, meta = ai_service.call_ai_with_meta(
            ctx.db, business_id, _actor(ctx), "automation", prompt,
            _GeneratedAutomation)
    except ai_service.AiNotConfigured as exc:
        return {"business_id": business_id, "created": False,
                "status": "not_configured", "message": str(exc),
                "draft_only": True, "never_auto_publishes": True}
    except ai_service.AiError as exc:
        raise ToolError("not_configured", str(exc),
                        status=getattr(exc, "status", 503)) from exc
    data = _check_definition_shape({
        "name": name or generated.name or "Untitled automation",
        "description": generated.description or description,
        "trigger_type": generated.trigger_type or "manual",
        "trigger_config": generated.trigger_config or {},
        "triggers": generated.triggers,
        "conditions": generated.conditions or {},
        "steps": generated.steps or [],
        "reentry_policy": generated.reentry_policy
        if generated.reentry_policy in ("once", "always", "cooldown")
        else "always",
        "cooldown_days": generated.cooldown_days
        if isinstance(generated.cooldown_days, int) else 30,
    })
    structural, detailed = _validation(ctx.db, business_id, data)
    if structural:
        raise _bad(
            "AI-generated graph is structurally invalid and was not "
            "saved: " + "; ".join(structural),
            {"errors": detailed, "structural_errors": structural,
             "generated": data})
    automation = Automation(status="draft", source="mcp_ai",
                            created_by_user_id=_actor(ctx))
    secret = _apply_definition(ctx, business_id, automation, data, "nl")
    ctx.db.add(automation)
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.create_from_description",
          entity_type="automation", entity_id=automation.id,
          details={"via": ctx.source, "draft": True,
                   "ai_task": "automation", "model": meta.get("model")})
    ctx.db.flush()
    out = _out(ctx.db, automation, detailed, created=True,
               draft_only=True, never_auto_publishes=True,
               ai={"task": "automation", "model": meta.get("model"),
                   "fallback_used": meta.get("fallback_used")},
               next_steps=["crm_validate_automation",
                           "crm_simulate_automation",
                           "crm_publish_automation"])
    if secret:
        out["webhook_secret"] = secret
    return out


# ------------------------------------------------------------ update
def _update_parse(ctx, args):
    business_id, automation = _get(ctx, args)
    if args.get("status") is not None \
            and args["status"] != automation.status:
        raise _bad("Status changes go through crm_publish_automation / "
                   "crm_pause_automation (confirm), not update.")
    data = _merged_definition(ctx, automation, args)
    if _graph_changed(automation, data):
        _pause_first(automation)
    detailed = _require_structural(ctx.db, business_id, data)
    return business_id, automation, data, detailed


def _update_preview(ctx, args):
    business_id, automation, data, detailed = _update_parse(ctx, args)
    return {"business_id": business_id, "automation_id": automation.id,
            "name": data["name"], "status": automation.status,
            "step_count": len(data["steps"]),
            "validation": {"valid": not detailed, "errors": detailed}}


def _update_automation(ctx, args):
    business_id, automation, data, detailed = _update_parse(ctx, args)
    secret = _apply_definition(ctx, business_id, automation, data,
                               "update")
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.update", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source,
                   "fields": sorted(k for k in args
                                    if k not in ("business_id",))})
    ctx.db.flush()
    out = _out(ctx.db, automation, detailed, updated=True)
    if secret:
        out["webhook_secret"] = secret
    return out


# ------------------------------------------------------- edit nodes
_SIDES = {"then": "then_steps", "else": "else_steps",
          "event": "event_steps", "timeout": "timeout_steps"}


def _path(value, key="path"):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 12:
        raise _bad(f"{key} must be a step path list like [2] or "
                   "[1, 'then', 0] or [0, 'event', 1]")
    for seg in value:
        if isinstance(seg, bool) or not isinstance(seg, (int, str)):
            raise _bad(f"{key} segments must be indexes or "
                       "then|else|event|timeout")
        if isinstance(seg, str) and seg not in _SIDES:
            raise _bad(f"{key} side must be then|else|event|timeout")
        if isinstance(seg, int) and seg < 0:
            raise _bad(f"{key} indexes must be >= 0")
    return list(value)


def _column(steps, parent_path):
    """The list addressed by a parent path ([] = top level,
    [i, 'then'] = branch Yes column, [i, 'event'] = wait-event
    column...). Creates the nested list when absent."""
    column = steps
    i = 0
    while i < len(parent_path):
        seg = parent_path[i]
        if not isinstance(seg, int) or seg >= len(column):
            raise _bad(f"step path {parent_path} does not exist")
        if i + 1 >= len(parent_path):
            raise _bad("parent_path must end with then|else|event|"
                       "timeout (or be [] for the top level)")
        side = parent_path[i + 1]
        if side not in _SIDES:
            raise _bad("parent_path must alternate index, side")
        step = column[seg]
        if not isinstance(step, dict):
            raise _bad(f"step path {parent_path} does not exist")
        cfg = step.setdefault("config", {})
        if not isinstance(cfg, dict):
            raise _bad(f"step at {parent_path[:i + 1]} config must be "
                       "an object")
        nested = cfg.setdefault(_SIDES[side], [])
        if not isinstance(nested, list):
            raise _bad(f"{_SIDES[side]} must be a list")
        column = nested
        i += 2
    return column


def _step_at(steps, path):
    if not path or not isinstance(path[-1], int):
        raise _bad("path must end with a step index, e.g. [2] or "
                   "[1, 'then', 0]")
    column = _column(steps, path[:-1])
    index = path[-1]
    if index >= len(column):
        raise _bad(f"step path {path} does not exist")
    return column, index


def _clean_step(value, key="step"):
    if not isinstance(value, dict) or not value.get("type"):
        raise _bad(f"{key} must be an object {{type, config}}")
    return _json_copy(value, key)


def _apply_node_ops(steps, operations):
    steps = copy.deepcopy(steps)
    for n, op in enumerate(operations):
        if not isinstance(op, dict):
            raise _bad(f"operations[{n}] must be an object")
        kind = op.get("op") or op.get("action")
        if kind in ("add", "insert"):
            column = _column(steps, _path(op.get("parent_path"),
                                          "parent_path"))
            index = op.get("index", len(column))
            if not isinstance(index, int) or isinstance(index, bool) \
                    or not 0 <= index <= len(column):
                raise _bad(f"operations[{n}].index out of range")
            column.insert(index, _clean_step(op.get("step")))
        elif kind in ("remove", "delete"):
            column, index = _step_at(steps, _path(op.get("path")))
            column.pop(index)
        elif kind in ("replace", "update", "edit"):
            column, index = _step_at(steps, _path(op.get("path")))
            if op.get("step") is not None:
                column[index] = _clean_step(op["step"])
            else:
                step = copy.deepcopy(column[index])
                if op.get("type"):
                    step["type"] = op["type"]
                if op.get("config") is not None:
                    if not isinstance(op["config"], dict):
                        raise _bad(f"operations[{n}].config must be an "
                                   "object")
                    if op.get("merge_config", True):
                        cfg = dict(step.get("config") or {})
                        cfg.update(_json_copy(op["config"], "config"))
                        # Explicit null clears a config key (e.g.
                        # sending_account_id / subject_override).
                        step["config"] = {k: v for k, v in cfg.items()
                                          if v is not None}
                    else:
                        step["config"] = _json_copy(op["config"],
                                                    "config")
                column[index] = step
        elif kind == "duplicate":
            column, index = _step_at(steps, _path(op.get("path")))
            at = op.get("index", index + 1)
            if not isinstance(at, int) or isinstance(at, bool) \
                    or not 0 <= at <= len(column):
                raise _bad(f"operations[{n}].index out of range")
            column.insert(at, copy.deepcopy(column[index]))
        elif kind in ("move", "reorder"):
            if op.get("path") is not None:
                column, index = _step_at(steps, _path(op.get("path")))
            else:
                column = _column(steps, _path(op.get("parent_path"),
                                              "parent_path"))
                index = op.get("from_index")
                if not isinstance(index, int) \
                        or not 0 <= index < len(column):
                    raise _bad(f"operations[{n}].from_index out of range")
            to = op.get("to_index")
            if not isinstance(to, int) or isinstance(to, bool) \
                    or not 0 <= to < len(column):
                raise _bad(f"operations[{n}].to_index out of range")
            column.insert(to, column.pop(index))
        else:
            raise _bad(f"operations[{n}].op must be add|remove|replace|"
                       "duplicate|move")
    return steps


def _operations(args, key="operations"):
    ops = args.get(key)
    if ops is None and args.get("op"):
        ops = [{k: v for k, v in args.items()
                if k not in ("business_id", "automation_id")}]
    if not isinstance(ops, list) or not ops or len(ops) > 50:
        raise _bad(f"{key} must be a list of 1-50 operations")
    return ops


def _edit_nodes_parse(ctx, args):
    business_id, automation = _get(ctx, args)
    _pause_first(automation)
    data = _merged_definition(ctx, automation, {})
    data["steps"] = _apply_node_ops(data["steps"], _operations(args))
    data = _check_definition_shape(data)
    detailed = _require_structural(ctx.db, business_id, data)
    return business_id, automation, data, detailed


def _edit_nodes_preview(ctx, args):
    business_id, automation, data, detailed = _edit_nodes_parse(ctx, args)
    return {"business_id": business_id, "automation_id": automation.id,
            "status": automation.status, "steps": data["steps"],
            "step_count": len(data["steps"]),
            "validation": {"valid": not detailed, "errors": detailed}}


def _edit_nodes(ctx, args):
    business_id, automation, data, detailed = _edit_nodes_parse(ctx, args)
    _apply_definition(ctx, business_id, automation, data, "edit_nodes")
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.edit_nodes", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source,
                   "operations": len(_operations(args))})
    ctx.db.flush()
    return _out(ctx.db, automation, detailed, updated=True)


# --------------------------------------------------- edit conditions
def _apply_condition_ops(conditions, operations):
    conditions = copy.deepcopy(conditions or {})
    if not isinstance(conditions, dict):
        raise _bad("conditions must be an object")
    conditions.setdefault("match", "all")
    conditions.setdefault("conditions", [])
    for n, op in enumerate(operations):
        if not isinstance(op, dict):
            raise _bad(f"operations[{n}] must be an object")
        kind = op.get("op") or op.get("action")
        rows = conditions.setdefault("conditions", [])
        groups = conditions.setdefault("groups", [])
        if kind in ("replace", "set"):
            if not isinstance(op.get("conditions"), dict):
                raise _bad(f"operations[{n}].conditions must be an object")
            conditions = _json_copy(op["conditions"], "conditions")
            conditions.setdefault("match", "all")
            conditions.setdefault("conditions", [])
        elif kind == "set_match":
            if op.get("match") not in ("all", "any"):
                raise _bad(f"operations[{n}].match must be all|any")
            conditions["match"] = op["match"]
        elif kind in ("add_row", "add_condition", "add"):
            row = op.get("condition") or op.get("row")
            if not isinstance(row, dict) or not row.get("field"):
                raise _bad(f"operations[{n}].condition needs a field")
            index = op.get("index", len(rows))
            if not isinstance(index, int) or not 0 <= index <= len(rows):
                raise _bad(f"operations[{n}].index out of range")
            rows.insert(index, _json_copy(row, "condition"))
        elif kind in ("remove_row", "remove_condition", "remove"):
            index = op.get("index")
            if not isinstance(index, int) or not 0 <= index < len(rows):
                raise _bad(f"operations[{n}].index out of range")
            rows.pop(index)
        elif kind in ("replace_row", "replace_condition", "update_row"):
            index = op.get("index")
            row = op.get("condition") or op.get("row")
            if not isinstance(index, int) or not 0 <= index < len(rows):
                raise _bad(f"operations[{n}].index out of range")
            if not isinstance(row, dict) or not row.get("field"):
                raise _bad(f"operations[{n}].condition needs a field")
            rows[index] = _json_copy(row, "condition")
        elif kind == "add_group":
            group = op.get("group") or op.get("conditions")
            if not isinstance(group, dict):
                raise _bad(f"operations[{n}].group must be a conditions "
                           "object")
            groups.append(_json_copy(group, "group"))
        elif kind == "remove_group":
            index = op.get("index")
            if not isinstance(index, int) \
                    or not 0 <= index < len(groups):
                raise _bad(f"operations[{n}].index out of range")
            groups.pop(index)
        elif kind == "replace_group":
            index = op.get("index")
            group = op.get("group") or op.get("conditions")
            if not isinstance(index, int) \
                    or not 0 <= index < len(groups):
                raise _bad(f"operations[{n}].index out of range")
            if not isinstance(group, dict):
                raise _bad(f"operations[{n}].group must be a conditions "
                           "object")
            groups[index] = _json_copy(group, "group")
        else:
            raise _bad(f"operations[{n}].op must be replace|set_match|"
                       "add_row|remove_row|replace_row|add_group|"
                       "remove_group|replace_group")
    return conditions


def _edit_conditions_parse(ctx, args):
    business_id, automation = _get(ctx, args)
    _pause_first(automation)
    data = _merged_definition(ctx, automation, {})
    ops = args.get("operations")
    if ops is None:
        if args.get("conditions") is not None:
            ops = [{"op": "replace", "conditions": args["conditions"]}]
        elif args.get("op"):
            ops = [{k: v for k, v in args.items()
                    if k not in ("business_id", "automation_id",
                                 "node_path")}]
        else:
            raise _bad("operations or conditions is required")
    if not isinstance(ops, list) or not ops or len(ops) > 50:
        raise _bad("operations must be a list of 1-50 operations")
    node_path = _path(args.get("node_path"), "node_path")
    if node_path:
        column, index = _step_at(data["steps"], node_path)
        step = column[index]
        if step.get("type") not in ("branch", "goal"):
            raise _bad("node_path must point at a branch or goal node "
                       "to edit its conditions")
        cfg = step.setdefault("config", {})
        cfg["conditions"] = _apply_condition_ops(
            cfg.get("conditions") or {}, ops)
        target = {"node_path": node_path, "node_type": step["type"]}
    else:
        data["conditions"] = _apply_condition_ops(data["conditions"], ops)
        target = {"node_path": None}
    data = _check_definition_shape(data)
    detailed = _require_structural(ctx.db, business_id, data)
    return business_id, automation, data, detailed, target


def _edit_conditions_preview(ctx, args):
    business_id, automation, data, detailed, target = \
        _edit_conditions_parse(ctx, args)
    return {"business_id": business_id, "automation_id": automation.id,
            "status": automation.status, **target,
            "conditions": data["conditions"], "steps": data["steps"],
            "validation": {"valid": not detailed, "errors": detailed}}


def _edit_conditions(ctx, args):
    business_id, automation, data, detailed, target = \
        _edit_conditions_parse(ctx, args)
    _apply_definition(ctx, business_id, automation, data,
                      "edit_conditions")
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.edit_conditions", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source, **target})
    ctx.db.flush()
    return _out(ctx.db, automation, detailed, updated=True, **target)


# ------------------------------------------------------------ publish
def _reach(ctx, business_id, conditions):
    """Exact entry-condition reach over this business's contacts."""
    ids = [row[0] for row in ctx.db.query(ContactBusiness.id).filter(
        ContactBusiness.business_id == business_id,
        ContactBusiness.deleted_at.is_(None)).all()]
    if not conditions or not (conditions.get("conditions")
                              or conditions.get("groups")):
        return {"contacts_total": len(ids), "contacts_matching": len(ids),
                "conditions_empty": True}
    matching = sum(
        1 for cb_id in ids
        if evaluate_conditions(ctx.db, business_id,
                               {"contact_business_id": cb_id}, conditions))
    return {"contacts_total": len(ids), "contacts_matching": matching,
            "conditions_empty": False}


def _simulate_sample(ctx, business_id, automation, args):
    cb_id = _str(args, "contact_business_id", 64)
    deal_id = _str(args, "deal_id", 64)
    if not cb_id and not deal_id:
        return None
    from .routers.automations import EnrollIn, _context, serialize_run
    try:
        context = _context(ctx.db, business_id, EnrollIn(
            contact_business_id=cb_id, deal_id=deal_id, dry_run=True))
    except Exception:
        raise _not_found("Sample contact/deal")
    savepoint = ctx.db.begin_nested()
    try:
        run = enroll(ctx.db, automation, context,
                     event_key=f"mcp-publish-simulate:{uuid.uuid4()}",
                     actor_id=_actor(ctx), dry_run=True, force=True)
        ctx.db.flush()
        out = serialize_run(ctx.db, run, detail=True)
    finally:
        savepoint.rollback()
    out.pop("id", None)
    out.pop("enrollment_id", None)
    out.pop("context", None)
    out["simulated"] = True
    out["side_effects"] = "none (rolled back)"
    return out


def _publish_parse(ctx, args):
    business_id, automation = _get(ctx, args)
    data = _merged_definition(ctx, automation, {})
    detailed = validate_automation_detailed(
        ctx.db, business_id, data["trigger_type"], data["trigger_config"],
        data["conditions"], data["steps"], data.get("triggers"))
    if detailed:
        raise _bad("Automation cannot publish: "
                   + "; ".join(e["message"] for e in detailed),
                   {"errors": detailed,
                    "automation_id": automation.id,
                    "status": automation.status})
    return business_id, automation, data


def _publish_preview(ctx, args):
    business_id, automation, data = _publish_parse(ctx, args)
    return {"business_id": business_id, "automation_id": automation.id,
            "name": automation.name, "from_status": automation.status,
            "to_status": "active",
            "already_active": automation.status == "active",
            "triggers": automation_triggers(automation),
            "conditions": data["conditions"],
            "step_count": len(data["steps"]),
            "reentry_policy": automation.reentry_policy,
            "validation": {"valid": True, "errors": []},
            "audience_reach": _reach(ctx, business_id,
                                     data["conditions"]),
            "simulate": _simulate_sample(ctx, business_id, automation,
                                         args)}


def _publish(ctx, args):
    business_id, automation, data = _publish_parse(ctx, args)
    preview = _publish_preview(ctx, args)
    automation.status = "active"
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.publish", entity_type="automation",
          entity_id=automation.id, details={"via": ctx.source})
    ctx.db.flush()
    return _out(ctx.db, automation, [], published=True,
                audience_reach=preview["audience_reach"],
                simulate=preview["simulate"])


# ------------------------------------------------------------ pause
def _pause_parse(ctx, args):
    business_id, automation = _get(ctx, args)
    action = _enum(args, "action", {"pause", "resume"}, default="pause")
    if action == "pause" and automation.status == "draft":
        raise _bad("A draft automation is not running; publish it "
                   "first or leave it as a draft.", status=409)
    if action == "resume" and automation.status == "draft":
        raise _bad("A draft cannot resume; use "
                   "crm_publish_automation.", status=409)
    if action == "resume" and automation.status == "paused":
        # Resume is a publish: the graph must still validate.
        _publish_parse(ctx, args)
    counts = {
        status: ctx.db.query(AutomationEnrollment).filter_by(
            automation_id=automation.id, status=status).count()
        for status in ("active", "waiting")}
    return business_id, automation, action, counts


def _pause_preview(ctx, args):
    business_id, automation, action, counts = _pause_parse(ctx, args)
    return {"business_id": business_id, "automation_id": automation.id,
            "name": automation.name, "action": action,
            "from_status": automation.status,
            "to_status": "paused" if action == "pause" else "active",
            "enrollments": counts,
            "note": ("Waiting enrollments are held while paused and "
                     "continue on resume." if action == "pause" else
                     "Held enrollments continue; new triggers fire.")}


def _pause(ctx, args):
    business_id, automation, action, counts = _pause_parse(ctx, args)
    automation.status = "paused" if action == "pause" else "active"
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action=f"automation.{action}", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source, "enrollments": counts})
    ctx.db.flush()
    return _out(ctx.db, automation, None, action=action,
                enrollments=counts)


# ------------------------------------------------------------ enroll
def _enroll_parse(ctx, args):
    business_id, automation = _get(ctx, args)
    if automation.status != "active":
        raise _bad(f"Automation is {automation.status}; only active "
                   "automations can enroll contacts (publish first).",
                   status=409)
    cb_ids = _str_list(args, "contact_business_ids", max_items=1000)
    single = _str(args, "contact_business_id", 64)
    if single and single not in cb_ids:
        cb_ids.append(single)
    deal_ids = _str_list(args, "deal_ids", max_items=1000)
    single_deal = _str(args, "deal_id", 64)
    if single_deal and single_deal not in deal_ids:
        deal_ids.append(single_deal)
    if not cb_ids and not deal_ids:
        raise _bad("contact_business_ids and/or deal_ids is required")
    if len(cb_ids) + len(deal_ids) > 1000:
        raise _bad("At most 1000 enrollments per call")
    contexts = []
    for cb_id in cb_ids:
        cb = ctx.db.query(ContactBusiness).filter_by(
            id=cb_id, business_id=business_id).first()
        if cb is None or cb.deleted_at:
            raise _not_found("Contact")
        contexts.append({"contact_business_id": cb.id})
    for deal_id in deal_ids:
        deal = ctx.db.query(Deal).filter_by(
            id=deal_id, business_id=business_id).first()
        if deal is None or deal.deleted_at:
            raise _not_found("Deal")
        context = {"deal_id": deal.id}
        if deal.contact_business_id:
            context["contact_business_id"] = deal.contact_business_id
        contexts.append(context)
    conditions = json.loads(automation.conditions or "{}")
    plan = []
    for context in contexts:
        if not evaluate_conditions(ctx.db, business_id, context,
                                   conditions):
            outcome = "skipped_conditions"
        elif not _reentry_ok(ctx.db, automation, context):
            outcome = "skipped_reentry"
        else:
            outcome = "eligible"
        plan.append({**context, "outcome": outcome})
    counts = {"requested": len(plan),
              "eligible": sum(1 for p in plan
                              if p["outcome"] == "eligible"),
              "skipped_conditions": sum(
                  1 for p in plan
                  if p["outcome"] == "skipped_conditions"),
              "skipped_reentry": sum(
                  1 for p in plan if p["outcome"] == "skipped_reentry")}
    return business_id, automation, plan, counts


def _enroll_preview(ctx, args):
    business_id, automation, plan, counts = _enroll_parse(ctx, args)
    return {"business_id": business_id, "automation_id": automation.id,
            "name": automation.name, "status": automation.status,
            "reentry_policy": automation.reentry_policy,
            "counts": counts,
            "confirm_required_above_50": counts["requested"] > 50,
            "note": "Eligible contacts enroll on confirm; entry "
                    "conditions and re-entry policy are rechecked at "
                    "execution. Email steps recheck suppression at "
                    "send time."}


def _enroll(ctx, args):
    business_id, automation, plan, counts = _enroll_parse(ctx, args)
    results = []
    enrolled = 0
    for item in plan:
        context = {k: v for k, v in item.items() if k != "outcome"}
        if item["outcome"] != "eligible":
            results.append({**context, "outcome": item["outcome"]})
            continue
        key = ctx.idempotency_key or str(uuid.uuid4())
        subject = context.get("contact_business_id") \
            or context.get("deal_id")
        run = enroll(ctx.db, automation, context,
                     event_key=f"mcp-enroll:{key}:{subject}",
                     actor_id=_actor(ctx), force=False)
        outcome = "enrolled" if run.status != "skipped" \
            else "skipped_reentry"
        enrolled += outcome == "enrolled"
        results.append({**context, "outcome": outcome,
                        "run_id": run.id, "run_status": run.status,
                        "enrollment_id": run.enrollment_id})
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.enroll", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source, "counts": counts,
                   "enrolled": enrolled})
    ctx.db.flush()
    return {"business_id": business_id, "automation_id": automation.id,
            "name": automation.name, "counts": counts,
            "enrolled": enrolled, "results": results}


# ------------------------------------------------------------ clone
def _clone_parse(ctx, args):
    business_id = _bid(ctx) if not args.get("automation_id") else None
    template_key = _str(args, "template_key", 80)
    if args.get("automation_id"):
        business_id, src = _get(ctx, args)
        data = _merged_definition(ctx, src, {})
        data["name"] = _str(args, "name", 200) or f"{src.name} (copy)"
        return business_id, data, {"automation_id": src.id,
                                   "template_key": src.template_key}
    if not template_key:
        raise _bad("template_key or automation_id is required")
    template = next((t for t in automation_templates()
                     if t["key"] == template_key), None)
    if template is None:
        raise _not_found("Automation template")
    data = _check_definition_shape({
        "name": _str(args, "name", 200) or template["name"],
        "description": template["description"],
        "trigger_type": template["trigger_type"],
        "trigger_config": template["trigger_config"],
        "triggers": None,
        "conditions": template["conditions"],
        "steps": template["steps"],
        "reentry_policy": template["reentry_policy"],
        "cooldown_days": template["cooldown_days"]})
    return business_id, data, {"automation_id": None,
                               "template_key": template_key}


def _clone_preview(ctx, args):
    business_id, data, source = _clone_parse(ctx, args)
    detailed = _require_structural(ctx.db, business_id, data)
    return {"business_id": business_id, "name": data["name"],
            "status": "draft", "draft_only": True, **source,
            "available_templates": [t["key"]
                                    for t in automation_templates()],
            "validation": {"valid": not detailed, "errors": detailed}}


def _clone(ctx, args):
    business_id, data, source = _clone_parse(ctx, args)
    detailed = _require_structural(ctx.db, business_id, data)
    automation = Automation(
        status="draft", is_template=False,
        template_key=source["template_key"],
        source="template" if source["template_key"]
        and not source["automation_id"] else "clone",
        created_by_user_id=_actor(ctx))
    secret = _apply_definition(ctx, business_id, automation, data,
                               "clone")
    ctx.db.add(automation)
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.clone", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source, **source})
    ctx.db.flush()
    out = _out(ctx.db, automation, detailed, created=True,
               draft_only=True, cloned_from=source)
    if secret:
        out["webhook_secret"] = secret
    return out


# ------------------------------------------------------------ delete
def _delete_parse(ctx, args):
    business_id, automation = _get(ctx, args)
    counts = {
        "enrollments": ctx.db.query(AutomationEnrollment).filter_by(
            automation_id=automation.id).count(),
        "waiting_enrollments": ctx.db.query(AutomationEnrollment)
        .filter_by(automation_id=automation.id, status="waiting")
        .count(),
        "runs": ctx.db.query(AutomationRun).filter_by(
            automation_id=automation.id).count()}
    return business_id, automation, counts


def _delete_preview(ctx, args):
    business_id, automation, counts = _delete_parse(ctx, args)
    return {"business_id": business_id, "automation_id": automation.id,
            "name": automation.name, "status": automation.status,
            **counts, "soft_delete": True,
            "note": "Soft-delete: the automation stops (paused) and "
                    "disappears from lists; run history is kept."}


def _delete(ctx, args):
    from .models import now as _now
    business_id, automation, counts = _delete_parse(ctx, args)
    automation.deleted_at = _now()
    automation.status = "paused"
    ctx.db.flush()
    audit(ctx.db, business_id=business_id, actor_id=_actor(ctx),
          action="automation.delete", entity_type="automation",
          entity_id=automation.id,
          details={"via": ctx.source, **counts})
    ctx.db.flush()
    return {"business_id": business_id, "automation_id": automation.id,
            "name": automation.name, "deleted": True,
            "soft_delete": True, **counts}


# ------------------------------------------------------------ register
_reg("crm_create_automation_from_description", "confirm",
     "Natural-language description -> DRAFT automation via the server "
     "OpenRouter automation task; returns graph + publish validation. "
     "Draft only, never auto-publishes; validate/simulate before "
     "crm_publish_automation. Not-configured AI returns "
     "status=not_configured and creates nothing.",
     {"description": _s("What the automation should do, e.g. 'new "
                        "lead -> intro email -> wait 3 days for reply "
                        "-> no reply = task for me'."),
      "name": _s("Optional name override.")},
     _create_from_description, preview=_nl_preview,
     required=("description",))
_reg("crm_create_automation", "auto",
     "Create a DRAFT automation from structured canvas steps JSON "
     "(triggers/conditions/steps/re-entry). Structural errors are "
     "rejected; publish-validation errors are returned on the draft. "
     "Never creates an active automation.",
     {**_DEF_FIELDS,
      "status": _s("Must be draft when given; activation is "
                   "crm_publish_automation.")},
     _create_automation, preview=_create_preview, required=("name",))
_reg("crm_update_automation", "auto",
     "Update an automation (partial merge; full steps/graph replace "
     "when given). Graph/condition/trigger edits to a live automation "
     "are pause-first. Status changes use publish/pause tools.",
     {**_AUTO_ID, **_DEF_FIELDS,
      "status": _s("Read-only here; use publish/pause to change.")},
     _update_automation, preview=_update_preview,
     required=("automation_id",))
_reg("crm_edit_automation_nodes", "auto",
     "Add/remove/replace/duplicate/move step nodes by step path "
     "([2], [1,'then',0], [0,'event',1]); edit node config incl. "
     "tag/list/template/stage/wait/goal/send_custom_email "
     "sending_account_id/subject_override (null clears a key). "
     "Pause-first for live automations.",
     {**_AUTO_ID,
      "operations": _arr(
          "Operations: {op:add,parent_path:[],index,step} | "
          "{op:remove,path} | {op:replace,path,step} or "
          "{op:replace,path,config,merge_config} | "
          "{op:duplicate,path,index} | {op:move,path,to_index} or "
          "{op:move,parent_path,from_index,to_index}. " + _STEPS_DESC,
          {"type": "object"})},
     _edit_nodes, preview=_edit_nodes_preview,
     required=("automation_id", "operations"))
_reg("crm_edit_automation_conditions", "auto",
     "Edit AND/OR condition rows + nested groups (entry gate, or a "
     "branch/goal node's conditions via node_path). Pause-first for "
     "live automations.",
     {**_AUTO_ID,
      "node_path": _arr("Branch/goal step path to edit instead of the "
                        "entry conditions, e.g. [1] or [0,'then',2].",
                        {}),
      "conditions": _obj("Full replacement conditions. "
                         + _CONDITIONS_DESC),
      "operations": _arr(
          "Operations: {op:replace,conditions} | {op:set_match,match} "
          "| {op:add_row,condition,index} | {op:remove_row,index} | "
          "{op:replace_row,index,condition} | {op:add_group,group} | "
          "{op:remove_group,index} | {op:replace_group,index,group}.",
          {"type": "object"})},
     _edit_conditions, preview=_edit_conditions_preview,
     required=("automation_id",))
_reg("crm_publish_automation", "confirm",
     "Publish/activate after publish validation (missing refs, "
     "unreachable steps, empty branches, loops, wait-without-timeout "
     "= structured node-pinned errors, nothing publishes). Preview "
     "shows triggers, exact audience reach, and an optional sample "
     "simulate dry-run.",
     {**_AUTO_ID,
      "contact_business_id": _s("Optional sample contact for the "
                                "preview simulate dry-run."),
      "deal_id": _s("Optional sample deal for the preview simulate.")},
     _publish, preview=_publish_preview, required=("automation_id",))
_reg("crm_pause_automation", "confirm",
     "Pause a live automation (waiting enrollments held) or resume a "
     "paused one (re-validated first; held enrollments continue).",
     {**_AUTO_ID, "action": _s("pause|resume (default pause).")},
     _pause, preview=_pause_preview, required=("automation_id",))
_reg("crm_enroll_in_automation", "confirm",
     "Manually enroll contact(s)/deal(s) into an ACTIVE automation; "
     "entry conditions + re-entry policy enforced with exact preview "
     "counts. Confirm + send rate + idempotency key (server "
     "generates when omitted).",
     {**_AUTO_ID,
      "contact_business_ids": _arr("Contact-business ids to enroll."),
      "contact_business_id": _s("Single contact-business id."),
      "deal_ids": _arr("Deal ids to enroll."),
      "deal_id": _s("Single deal id.")},
     _enroll, preview=_enroll_preview, required=("automation_id",),
     send=True)
_reg("crm_clone_automation_template", "confirm",
     "Clone a template-gallery automation (template_key) or an "
     "existing automation (automation_id) into a new DRAFT.",
     {"template_key": _s("Template key: " + "|".join(
         t["key"] for t in automation_templates()) + "."),
      "automation_id": _s("Existing automation to clone instead."),
      "name": _s("Name for the draft (default template name / "
                 "'<name> (copy)').")},
     _clone, preview=_clone_preview)
_reg("crm_delete_automation", "confirm",
     "Soft-delete an automation (stops it, hides it, keeps run "
     "history). Preview shows enrollment/run counts.",
     _AUTO_ID, _delete, preview=_delete_preview,
     required=("automation_id",))
