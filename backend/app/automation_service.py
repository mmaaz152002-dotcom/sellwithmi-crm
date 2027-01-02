"""Phase 9 automation engine: event emitter, conditions, actions, delays.

Design notes:
- emit_event() is called by existing routers/services inside their transaction
  (caller commits). Actions mutate the same session; external effects are
  queued (email) or signed webhook POSTs with SSRF guard.
- Runs are idempotent per (automation, event_key). Re-entry policy is checked
  against prior enrollments for the same contact (or deal).
- Loop protection: max 50 executed steps per run, event depth max 3 (actions
  that emit events pass depth+1), branch nesting validated at save time.
- Dry-run creates run/step logs only; no other side effects.
"""
import hashlib, hmac, ipaddress, json, socket, urllib.request, uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from .config import get_settings
from .deal_payments import reverse_deal_payment, sync_deal_payment_status
from .system_log_service import log_system_event, log_warning
from .models import (Automation, AutomationEnrollment, AutomationRun,
                     AutomationStepLog, ContactBusiness, ContactList,
                     ContactListMember, ContactTag, Conversation, CustomField,
                     CustomFieldValue, Deal, DealActivity, DealExit,
                     DealLineItem, DealStageHistory, EmailJob, EmailSend,
                     EmailSequence, EmailTemplate, ExitReason, Invoice,
                     LeadForm, Membership, Notification, Pipeline,
                     PipelineStage, Product, SendingAccount,
                     SequenceEnrollment, Subscription, Tag, TimelineEvent,
                     User)

TRIGGERS = {
    "contact_created", "form_submitted", "tag_added", "list_added",
    "lifecycle_changed", "deal_created", "deal_stage_changed", "deal_won",
    "deal_lost", "reply_received", "email_opened", "email_clicked",
    "email_bounced", "email_unsubscribed", "payment_succeeded",
    "payment_failed", "trial_ending", "renewal_due", "invoice_overdue",
    "no_reply", "manual", "webhook", "custom_event",
}
SCHEDULED_TRIGGERS = {"trial_ending", "renewal_due", "invoice_overdue", "no_reply"}
ACTIONS = {
    "add_tag", "remove_tag", "add_list", "remove_list", "update_lifecycle",
    "update_score", "assign_owner", "update_custom_field", "create_deal",
    "move_deal", "mark_deal_won", "mark_deal_lost", "create_next_action",
    "send_email", "send_custom_email", "enroll_sequence",
    "stop_sequence", "notify", "wait", "branch", "goal", "end",
    "webhook", "ai",
}
# Wait-for-event names (canvas short names) -> internal emit_event types.
WAIT_EVENTS = {
    "reply": "reply_received", "reply_received": "reply_received",
    "open": "email_opened", "email_opened": "email_opened",
    "click": "email_clicked", "email_clicked": "email_clicked",
    "tag": "tag_added", "tag_added": "tag_added",
}
CONDITION_FIELDS = {
    "tag", "tags", "tag_id", "list", "lists", "list_id",
    "lifecycle", "lifecycle_stage", "lead_score", "score",
    "email_status", "consent_status", "source", "owner_user_id",
    "company_id", "country", "city", "language", "email",
    "classification", "reply_classification",
    "deal_status", "status", "pipeline_id", "stage_id", "stage_name",
    "deal_stage", "deal_value_minor", "deal_value", "mrr_minor",
    "one_time_minor", "probability", "currency",
    "subscription_status", "email_activity", "email_sent_count",
    "email_opened_count", "email_clicked_count", "email_reply_count",
    "product", "product_id", "product_owned", "product_owned_id",
    "business_id",
}
CLASSIFICATIONS = {"interested", "question", "not_interested", "auto_reply",
                   "other", "needs_review"}
SUBSCRIPTION_STATUSES = {"trial", "active", "past_due", "paused",
                         "cancelled", "expired"}
EMAIL_ACTIVITY = {"sent", "opened", "clicked", "replied", "bounced",
                  "failed", "queued"}
EXIT_CATEGORIES = {"price", "timing", "no_reply", "competitor",
                   "not_interested", "no_budget", "wrong_fit",
                   "chose_alternative", "no_need", "missing_feature",
                   "trust_concern", "other"}
MAX_STEPS = 50
MAX_DEPTH = 3


def normalize_triggers(trigger_type, trigger_config, triggers=None):
    """Multi-trigger (Phase B): any-of list of {trigger_type, trigger_config}.

    Stored inside trigger_config JSON under "triggers" (no migration);
    trigger_type/trigger_config columns keep the FIRST trigger so existing
    queries/clients keep working. Returns (primary_type, stored_config,
    trigger_list) where stored_config = primary config + "triggers".
    Backward compatible: a single legacy trigger yields a one-item list."""
    cfg = dict(trigger_config or {}) if isinstance(trigger_config, dict) else {}
    raw = triggers if triggers is not None else cfg.pop("triggers", None)
    items = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("trigger_type"):
                sub = item.get("trigger_config")
                items.append({"trigger_type": str(item["trigger_type"]),
                              "trigger_config": dict(sub) if isinstance(sub, dict) else {}})
    if not items:
        items = [{"trigger_type": trigger_type, "trigger_config": cfg}]
    primary = items[0]
    stored = dict(primary["trigger_config"])
    if len(items) > 1:
        stored["triggers"] = items
    return primary["trigger_type"], stored, items


def automation_triggers(automation):
    """Trigger list for a stored automation (legacy single -> one item)."""
    cfg = _json(automation.trigger_config, {})
    _, _, items = normalize_triggers(automation.trigger_type, cfg)
    return items


def parse_datetime(value):
    """ISO datetime (accepts trailing Z / date-only) -> aware UTC or None."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return aware(dt)


def now():
    return datetime.now(timezone.utc)


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _json(value, default):
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        return parsed if isinstance(parsed, type(default)) else default
    except Exception:
        return default


# ---------------------------------------------------------------- validation
# Structured errors: {path, step_index, step_path, field, message}. `path` is a
# JSON-ish locator ("steps[1].config.then_steps[0].config.template_name"),
# `step_path` the canvas node address ([1, "then", 0]); both None-ish for
# trigger/condition errors so the builder can pin errors to nodes.
def _err(path, field, message, step_path=None):
    return {"path": path, "step_index": step_path[0] if step_path else None,
            "step_path": step_path, "field": field, "message": message}


def _step_path_str(step_path):
    out = "steps"
    for part in step_path:
        out += f"[{part}]" if isinstance(part, int) else f".config.{part}_steps"
    return out


def validate_automation(trigger_type, trigger_config, conditions, steps,
                        triggers=None):
    """Structural validation (message list) gating every save, drafts included."""
    return [e["message"] for e in
            _validate_structural(trigger_type, trigger_config, conditions,
                                 steps, triggers)]


def _validate_structural(trigger_type, trigger_config, conditions, steps,
                         triggers=None):
    errors = []
    if not isinstance(trigger_config, dict):
        errors.append(_err("trigger_config", "trigger_config",
                           "trigger_config must be an object"))
        trigger_config = {}
    _, _, items = normalize_triggers(trigger_type, trigger_config, triggers)
    if triggers is not None and (not isinstance(triggers, list) or not triggers):
        errors.append(_err("triggers", "triggers",
                           "At least one trigger is required"))
    for i, item in enumerate(items):
        if item["trigger_type"] not in TRIGGERS:
            errors.append(_err(
                f"triggers[{i}].trigger_type" if len(items) > 1 else "trigger_type",
                "trigger_type",
                f"Unknown trigger_type: {item['trigger_type']}"))
    errors += _validate_conditions_detailed(conditions, "conditions", None)
    errors += _validate_steps_detailed(steps, depth=0, step_path=[])
    return errors


def _validate_conditions(conditions):
    return [e["message"] for e in
            _validate_conditions_detailed(conditions, "conditions", None)]


def _validate_conditions_detailed(conditions, path, step_path):
    if conditions in (None, {}):
        return []
    if not isinstance(conditions, dict):
        return [_err(path, "conditions", "conditions must be an object", step_path)]
    errors = []
    if conditions.get("match", "all") not in ("all", "any"):
        errors.append(_err(f"{path}.match", "match",
                           "conditions.match must be all|any", step_path))
    rows = conditions.get("conditions") or []
    if not isinstance(rows, list):
        return errors + [_err(f"{path}.conditions", "conditions",
                              "conditions.conditions must be a list", step_path)]
    for i, c in enumerate(rows):
        if isinstance(c, dict) and ("conditions" in c or "groups" in c) \
                and not c.get("field"):
            # Nested AND/OR group written as a row.
            errors += _validate_conditions_detailed(
                c, f"{path}.conditions[{i}]", step_path)
        elif not isinstance(c, dict) or not c.get("field"):
            errors.append(_err(f"{path}.conditions[{i}].field", "field",
                               "Each condition needs a field", step_path))
        elif c.get("op", "eq") not in ("eq", "ne", "gt", "gte", "lt", "lte",
                                       "contains", "in", "exists", "not_exists"):
            errors.append(_err(f"{path}.conditions[{i}].op", "op",
                               f"Unknown condition op: {c.get('op')}", step_path))
    groups = conditions.get("groups") or []
    if not isinstance(groups, list):
        errors.append(_err(f"{path}.groups", "groups",
                           "conditions.groups must be a list", step_path))
    else:
        for i, group in enumerate(groups):
            errors += _validate_conditions_detailed(
                group, f"{path}.groups[{i}]", step_path)
    return errors


def _condition_rows(conditions):
    """All leaf rows in a (possibly grouped) conditions object."""
    rows = []
    if not isinstance(conditions, dict):
        return rows
    for c in conditions.get("conditions") or []:
        if isinstance(c, dict) and c.get("field"):
            rows.append(c)
        elif isinstance(c, dict):
            rows += _condition_rows(c)
    for group in conditions.get("groups") or []:
        rows += _condition_rows(group)
    return rows


def _conditions_empty(conditions):
    return not _condition_rows(conditions or {})


def _validate_steps(steps, depth):
    return [e["message"] for e in _validate_steps_detailed(steps, depth, [])]


def _validate_steps_detailed(steps, depth, step_path):
    if not isinstance(steps, list):
        return [_err(_step_path_str(step_path) if step_path else "steps",
                     "steps", "steps must be a list", step_path or None)]
    if len(steps) > MAX_STEPS:
        return [_err("steps", "steps", f"Too many steps (max {MAX_STEPS})")]
    errors = []
    for i, step in enumerate(steps):
        here = step_path + [i]
        base = _step_path_str(here)
        if not isinstance(step, dict) or step.get("type") not in ACTIONS:
            errors.append(_err(f"{base}.type", "type",
                               f"Unknown step type: {(step or {}).get('type')}", here))
            continue
        cfg = step.get("config") or {}
        if not isinstance(cfg, dict):
            errors.append(_err(f"{base}.config", "config",
                               f"Step {step['type']} config must be an object", here))
            cfg = {}
        if step["type"] == "branch":
            if depth >= 3:
                errors.append(_err(base, "type",
                                   "Branch nesting too deep (max 3)", here))
            errors += _validate_conditions_detailed(
                cfg.get("conditions") or {}, f"{base}.config.conditions", here)
            errors += _validate_steps_detailed(
                cfg.get("then_steps") or [], depth + 1, here + ["then"])
            errors += _validate_steps_detailed(
                cfg.get("else_steps") or [], depth + 1, here + ["else"])
        if step["type"] == "goal":
            errors += _validate_conditions_detailed(
                cfg.get("conditions") or {}, f"{base}.config.conditions", here)
        if step["type"] == "wait":
            mode = cfg.get("mode") or "delay"
            if mode not in ("delay", "until", "event"):
                errors.append(_err(f"{base}.config.mode", "mode",
                                   "wait mode must be delay|until|event", here))
            hours = cfg.get("hours") or 0
            days = cfg.get("days") or 0
            if not (isinstance(hours, (int, float)) and isinstance(days, (int, float))):
                errors.append(_err(f"{base}.config.days", "days",
                                   "wait hours/days must be numbers", here))
            elif hours < 0 or days < 0 or hours + days * 24 > 24 * 365:
                errors.append(_err(f"{base}.config.days", "days",
                                   "wait must be between 0 and 365 days", here))
            if mode == "until" and (cfg.get("until") or cfg.get("until_at")):
                if parse_datetime(cfg.get("until") or cfg.get("until_at")) is None:
                    errors.append(_err(f"{base}.config.until", "until",
                                       "wait until must be an ISO date/time", here))
            if mode == "event":
                if depth >= 3:
                    errors.append(_err(base, "type",
                                       "Branch nesting too deep (max 3)", here))
                if (cfg.get("event") or "") not in WAIT_EVENTS:
                    errors.append(_err(f"{base}.config.event", "event",
                                       "wait event must be reply|open|click|tag",
                                       here))
                timeout = cfg.get("timeout") if isinstance(cfg.get("timeout"), dict) else {}
                t_days = cfg.get("timeout_days", timeout.get("days")) or 0
                t_hours = cfg.get("timeout_hours", timeout.get("hours")) or 0
                if not (isinstance(t_days, (int, float))
                        and isinstance(t_hours, (int, float))) \
                        or t_days < 0 or t_hours < 0 \
                        or t_days * 24 + t_hours > 24 * 365:
                    errors.append(_err(f"{base}.config.timeout_days",
                                       "timeout_days",
                                       "wait timeout must be between 0 and 365 days",
                                       here))
                errors += _validate_steps_detailed(
                    cfg.get("event_steps") or [], depth + 1, here + ["event"])
                errors += _validate_steps_detailed(
                    cfg.get("timeout_steps") or [], depth + 1, here + ["timeout"])
        if step["type"] == "webhook" and cfg.get("url"):
            parsed = urlparse(str(cfg["url"]))
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                errors.append(_err(f"{base}.config.url", "url",
                                   "webhook url must be http(s) with a host", here))
    return errors


def validate_automation_detailed(db, business_id, trigger_type, trigger_config,
                                 conditions, steps, triggers=None):
    """Publish-grade validation: structural checks + required fields + every
    referenced tag/list/template/pipeline/stage/sequence/user/custom-field
    must exist in this business, plus Phase B unreachable/empty-branch/
    self-trigger-loop checks. Drafts may be saved without passing this;
    publishing (status=active) may not. Runtime fallbacks are honoured:
    add_tag/add_list by name auto-create, so only a missing name/id is an
    error there, while remove_* must reference an existing row."""
    errors = _validate_structural(trigger_type, trigger_config, conditions,
                                  steps, triggers)
    _, _, items = normalize_triggers(
        trigger_type, trigger_config if isinstance(trigger_config, dict) else {},
        triggers)
    _validate_trigger_refs(db, business_id, items, errors)
    _validate_condition_refs(db, business_id, conditions, "conditions", None,
                             errors)
    if isinstance(steps, list):
        _validate_step_refs(db, business_id, steps, [], errors)
        _validate_loops(items, steps, errors)
    return errors


def _collect_steps(steps, step_path=None):
    """(step, path) for every step incl. branch/wait-event columns."""
    out = []
    for i, step in enumerate(steps or []):
        if not isinstance(step, dict):
            continue
        here = (step_path or []) + [i]
        out.append((step, here))
        cfg = step.get("config") if isinstance(step.get("config"), dict) else {}
        for side in ("then", "else", "event", "timeout"):
            out += _collect_steps(cfg.get(f"{side}_steps") or [], here + [side])
    return out


def _validate_loops(items, steps, errors):
    """Block obvious self-retriggering loops at publish (engine depth/step
    guards remain the runtime backstop)."""
    collected = _collect_steps(steps)
    for item in items:
        cfg = item["trigger_config"]
        for step, path in collected:
            scfg = step.get("config") if isinstance(step.get("config"), dict) else {}
            loop = (
                item["trigger_type"] == "tag_added"
                and step.get("type") == "add_tag"
                and ((cfg.get("tag_id") and cfg["tag_id"] == scfg.get("tag_id"))
                     or (cfg.get("tag_name")
                         and cfg["tag_name"] == scfg.get("tag_name"))))
            loop = loop or (
                item["trigger_type"] == "list_added"
                and step.get("type") == "add_list"
                and ((cfg.get("list_id") and cfg["list_id"] == scfg.get("list_id"))
                     or (cfg.get("list_name")
                         and cfg["list_name"] == scfg.get("list_name"))))
            loop = loop or (
                item["trigger_type"] == "lifecycle_changed"
                and step.get("type") == "update_lifecycle"
                and cfg.get("lifecycle_stage")
                and cfg["lifecycle_stage"] in (scfg.get("lifecycle_stage"),
                                               scfg.get("value")))
            loop = loop or (
                item["trigger_type"] == "deal_stage_changed"
                and step.get("type") in ("move_deal", "mark_deal_won")
                and ((cfg.get("stage_id") and cfg["stage_id"] == scfg.get("stage_id"))
                     or (cfg.get("stage_name")
                         and cfg["stage_name"] == scfg.get("stage_name"))))
            if loop:
                errors.append(_err(
                    _step_path_str(path), "type",
                    "Loop: this step re-fires the automation's own trigger "
                    f"({item['trigger_type']})", path))


def _validate_trigger_refs(db, business_id, items, errors):
    for i, item in enumerate(items):
        cfg = item["trigger_config"]
        prefix = f"triggers[{i}].trigger_config" if len(items) > 1 \
            else "trigger_config"

        def bad(field, message):
            errors.append(_err(f"{prefix}.{field}", field, message))

        if cfg.get("tag_id") and not _exists(db, Tag, business_id, cfg["tag_id"]):
            bad("tag_id", "Trigger tag not found in this business")
        elif cfg.get("tag_name") and not _exists(
                db, Tag, business_id, name=cfg["tag_name"]):
            bad("tag_name", "Trigger tag not found in this business")
        if cfg.get("list_id") and not _exists(
                db, ContactList, business_id, cfg["list_id"]):
            bad("list_id", "Trigger list not found in this business")
        elif cfg.get("list_name") and not _exists(
                db, ContactList, business_id, name=cfg["list_name"]):
            bad("list_name", "Trigger list not found in this business")
        if cfg.get("form_id") and not _exists(
                db, LeadForm, business_id, cfg["form_id"]):
            bad("form_id", "Trigger form not found in this business")
        elif cfg.get("form_name") and not _exists(
                db, LeadForm, business_id, name=cfg["form_name"]):
            bad("form_name", "Trigger form not found in this business")
        if cfg.get("pipeline_id") and not _exists(
                db, Pipeline, business_id, cfg["pipeline_id"]):
            bad("pipeline_id", "Trigger pipeline not found in this business")
        if cfg.get("stage_id") and not _exists(
                db, PipelineStage, business_id, cfg["stage_id"]):
            bad("stage_id", "Trigger stage not found in this business")
        elif cfg.get("stage_name") and not _exists(
                db, PipelineStage, business_id, name=cfg["stage_name"]):
            bad("stage_name", "Trigger stage not found in this business")
        if cfg.get("classification") \
                and cfg["classification"] not in CLASSIFICATIONS:
            bad("classification", "Unknown reply classification")


def _validate_condition_refs(db, business_id, conditions, path, step_path,
                             errors):
    for row in _condition_rows(conditions or {}):
        field, value = str(row.get("field") or ""), row.get("value")
        values = value if isinstance(value, list) else [value]
        values = [v for v in values if v not in (None, "")]

        def bad(message):
            errors.append(_err(f"{path}.conditions", "conditions", message,
                               step_path))

        if field.startswith("custom."):
            key = field.split(".", 1)[1]
            if not db.query(CustomField).filter_by(
                    business_id=business_id, key=key).first():
                bad(f"Custom field “{key}” not found in this business")
            continue
        if field not in CONDITION_FIELDS:
            bad(f"Unknown condition field: {field}")
            continue
        if row.get("op") in ("exists", "not_exists"):
            continue
        checks = {
            "tag": (Tag, "name"), "tags": (Tag, "name"),
            "list": (ContactList, "name"), "lists": (ContactList, "name"),
            "tag_id": (Tag, "id"), "list_id": (ContactList, "id"),
            "stage_name": (PipelineStage, "name"),
            "deal_stage": (PipelineStage, "name"),
            "stage_id": (PipelineStage, "id"),
            "product": (Product, "name"), "product_owned": (Product, "name"),
            "product_id": (Product, "id"),
            "product_owned_id": (Product, "id"),
        }
        if field in checks and values:
            model, attr = checks[field]
            for v in values:
                q = db.query(model).filter_by(business_id=business_id)
                q = q.filter_by(**{attr: v})
                if model is Product:
                    q = q.filter(Product.deleted_at.is_(None))
                if not q.first():
                    bad(f"Condition value “{v}” for {field} not found "
                        "in this business")
        elif field in ("classification", "reply_classification"):
            for v in values:
                if v not in CLASSIFICATIONS:
                    bad(f"Unknown reply classification: {v}")
        elif field == "subscription_status":
            for v in values:
                if v not in SUBSCRIPTION_STATUSES:
                    bad(f"Unknown subscription status: {v}")
        elif field == "email_activity":
            for v in values:
                if v not in EMAIL_ACTIVITY:
                    bad(f"Unknown email activity: {v}")


def _has_email_body(cfg) -> bool:
    """True when a custom email body has real content. The block
    editor's starter placeholder ("Write something…") alone does not
    count — opening the panel autosaves it, and publishing must not
    send placeholder text to contacts."""
    text = str(cfg.get("body_text") or "")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()
             and not ln.strip().startswith("You are receiving this email")]
    if lines:
        return lines != ["Write something…"]
    html = str(cfg.get("body_html") or "")
    if html:
        return "Write something" not in html
    return bool(cfg.get("design_json"))


def _exists(db, model, business_id, row_id=None, name=None, **extra):
    q = db.query(model).filter_by(business_id=business_id, **extra)
    if row_id:
        return q.filter_by(id=row_id).first() is not None
    if name:
        return q.filter_by(name=name).first() is not None
    return q.first() is not None


def _validate_step_refs(db, business_id, steps, step_path, errors):
    after_end = False
    for i, step in enumerate(steps):
        if not isinstance(step, dict) or step.get("type") not in ACTIONS:
            continue
        if after_end:
            errors.append(_err(
                _step_path_str(step_path + [i]), "type",
                "Unreachable step: it sits after an End node in the same "
                "column — move it above End or delete it", step_path + [i]))
        if step.get("type") == "end":
            after_end = True
        here = step_path + [i]
        base = _step_path_str(here) + ".config"
        cfg = step.get("config") if isinstance(step.get("config"), dict) else {}
        kind = step["type"]

        def bad(field, message):
            errors.append(_err(f"{base}.{field}", field, message, here))

        if kind in ("send_custom_email", "send_email") and \
                cfg.get("sending_account_id") and not _exists(
                    db, SendingAccount, business_id,
                    cfg["sending_account_id"]):
            bad("sending_account_id",
                "Chosen sender is not available in this business — "
                "pick another sender or use the business default")
        if kind in ("add_tag", "remove_tag"):
            if not (cfg.get("tag_id") or cfg.get("tag_name")):
                bad("tag_name", "Choose a tag")
            elif cfg.get("tag_id") and not _exists(db, Tag, business_id, cfg["tag_id"]):
                bad("tag_id", "Tag not found in this business")
            elif kind == "remove_tag" and not cfg.get("tag_id") and not _exists(
                    db, Tag, business_id, name=cfg["tag_name"]):
                bad("tag_name", f"Tag “{cfg['tag_name']}” not found in this business")
        elif kind in ("add_list", "remove_list"):
            if not (cfg.get("list_id") or cfg.get("list_name")):
                bad("list_name", "Choose a list")
            elif cfg.get("list_id") and not _exists(
                    db, ContactList, business_id, cfg["list_id"]):
                bad("list_id", "List not found in this business")
            elif kind == "remove_list" and not cfg.get("list_id") and not _exists(
                    db, ContactList, business_id, name=cfg["list_name"]):
                bad("list_name", f"List “{cfg['list_name']}” not found in this business")
        elif kind == "update_lifecycle":
            if not (cfg.get("lifecycle_stage") or cfg.get("value")):
                bad("lifecycle_stage", "Choose a lifecycle stage")
        elif kind == "update_score":
            if cfg.get("score") is None and not cfg.get("delta"):
                bad("delta", "Set a score change (delta) or an absolute score")
            elif cfg.get("score") is not None and not (
                    isinstance(cfg["score"], (int, float))
                    and 0 <= cfg["score"] <= 100):
                bad("score", "Score must be between 0 and 100")
            elif cfg.get("delta") is not None and not (
                    isinstance(cfg["delta"], (int, float))
                    and -100 <= cfg["delta"] <= 100):
                bad("delta", "Score change must be between -100 and 100")
        elif kind == "assign_owner":
            user_id = cfg.get("user_id") or cfg.get("owner_user_id")
            if not user_id:
                bad("user_id", "Choose an owner")
            elif not _exists(db, Membership, business_id, user_id=user_id):
                bad("user_id", "Owner is not a member of this business")
        elif kind == "update_custom_field":
            if not (cfg.get("custom_field_id") or cfg.get("key")):
                bad("key", "Choose a custom field")
            elif cfg.get("custom_field_id") and not _exists(
                    db, CustomField, business_id, cfg["custom_field_id"]):
                bad("key", "Custom field not found in this business")
            elif not cfg.get("custom_field_id") and not db.query(
                    CustomField).filter_by(
                    business_id=business_id, key=cfg["key"]).first():
                bad("key", "Custom field not found in this business")
        elif kind == "create_deal":
            if cfg.get("owner_user_id") and not _exists(
                    db, Membership, business_id,
                    user_id=cfg["owner_user_id"]):
                bad("owner_user_id",
                    "Deal owner is not a member of this business")
            pipeline = None
            if cfg.get("pipeline_id") or cfg.get("pipeline_name"):
                q = db.query(Pipeline).filter_by(business_id=business_id)
                pipeline = (q.filter_by(id=cfg["pipeline_id"]).first()
                            if cfg.get("pipeline_id")
                            else q.filter_by(name=cfg["pipeline_name"]).first())
                if not pipeline:
                    bad("pipeline_name", "Pipeline not found in this business")
            if (cfg.get("stage_id") or cfg.get("stage_name")) and pipeline is not None:
                q = db.query(PipelineStage).filter_by(
                    business_id=business_id, pipeline_id=pipeline.id)
                stage = (q.filter_by(id=cfg["stage_id"]).first()
                         if cfg.get("stage_id")
                         else q.filter_by(name=cfg["stage_name"]).first())
                if not stage:
                    bad("stage_name", "Stage not found in the chosen pipeline")
            elif cfg.get("stage_id") and not _exists(
                    db, PipelineStage, business_id, cfg["stage_id"]):
                bad("stage_id", "Stage not found in this business")
        elif kind == "move_deal":
            if not (cfg.get("stage_id") or cfg.get("stage_name")):
                bad("stage_name", "Choose the stage to move the deal to")
            else:
                q = db.query(PipelineStage).filter_by(business_id=business_id)
                if cfg.get("pipeline_id"):
                    q = q.filter_by(pipeline_id=cfg["pipeline_id"])
                stage = (q.filter_by(id=cfg["stage_id"]).first()
                         if cfg.get("stage_id")
                         else q.filter_by(name=cfg["stage_name"]).first())
                if not stage:
                    bad("stage_name", "Stage not found in this business")
                elif stage.is_lost:
                    bad("stage_name",
                        "Automation cannot move a deal to Lost without an exit reason")
        elif kind in ("mark_deal_won", "mark_deal_lost"):
            if kind == "mark_deal_won" and (cfg.get("stage_id")
                                            or cfg.get("stage_name")):
                q = db.query(PipelineStage).filter_by(business_id=business_id)
                if cfg.get("pipeline_id"):
                    q = q.filter_by(pipeline_id=cfg["pipeline_id"])
                stage = (q.filter_by(id=cfg["stage_id"]).first()
                         if cfg.get("stage_id")
                         else q.filter_by(name=cfg["stage_name"]).first())
                if not stage:
                    bad("stage_name", "Won stage not found in this business")
                elif not stage.is_won:
                    bad("stage_name", "Chosen stage is not a Won stage")
            if kind == "mark_deal_lost":
                if cfg.get("exit_reason_id"):
                    if not _exists(db, ExitReason, business_id,
                                   cfg["exit_reason_id"]):
                        bad("exit_reason_id",
                            "Exit reason not found in this business")
                elif cfg.get("exit_reason_name"):
                    if not _exists(db, ExitReason, business_id,
                                   name=cfg["exit_reason_name"]):
                        bad("exit_reason_name",
                            "Exit reason not found in this business")
                elif cfg.get("exit_category") or cfg.get("category"):
                    if (cfg.get("exit_category") or cfg.get("category")) \
                            not in EXIT_CATEGORIES:
                        bad("exit_category", "Unknown exit reason category")
                else:
                    bad("exit_reason_name",
                        "Choose an exit reason for marking the deal lost")
        elif kind == "create_next_action":
            if cfg.get("user_id") and not _exists(
                    db, Membership, business_id, user_id=cfg["user_id"]):
                bad("user_id", "Assignee is not a member of this business")
            if cfg.get("priority") and cfg["priority"] not in (
                    "low", "normal", "high", "urgent"):
                bad("priority", "Unknown task priority")
            due = cfg.get("due_in_days")
            if due is not None and not (
                    isinstance(due, (int, float)) and 0 <= due <= 365):
                bad("due_in_days", "Due in days must be between 0 and 365")
        elif kind == "send_custom_email":
            if not cfg.get("subject"):
                bad("subject", "Write a subject for the custom email")
            if not _has_email_body(cfg):
                bad("body_text", "Write the custom email body")
        elif kind == "send_email":
            has_custom = _has_email_body(cfg)
            if cfg.get("template_id") or cfg.get("template_name"):
                q = db.query(EmailTemplate).filter_by(
                    business_id=business_id, visibility="shared").filter(
                    EmailTemplate.deleted_at.is_(None))
                template = (q.filter_by(id=cfg["template_id"]).first()
                            if cfg.get("template_id")
                            else q.filter_by(name=cfg["template_name"]).first())
                if not template:
                    bad("template_name",
                        "Shared email template not found in this business")
            elif not has_custom:
                bad("template_name", "Choose an email template or write a custom email")
            elif not cfg.get("subject"):
                bad("subject", "Write a subject for the custom email")
        elif kind in ("enroll_sequence", "stop_sequence"):
            if cfg.get("sequence_id") or cfg.get("sequence_name"):
                q = db.query(EmailSequence).filter_by(business_id=business_id).filter(
                    EmailSequence.deleted_at.is_(None))
                seq = (q.filter_by(id=cfg["sequence_id"]).first()
                       if cfg.get("sequence_id")
                       else q.filter_by(name=cfg["sequence_name"]).first())
                if not seq:
                    bad("sequence_name", "Sequence not found in this business")
            elif kind == "enroll_sequence":
                bad("sequence_name", "Choose a sequence")
            # stop_sequence with no sequence = stop all (valid).
        elif kind == "notify":
            if cfg.get("user_id") and not _exists(
                    db, Membership, business_id, user_id=cfg["user_id"]):
                bad("user_id", "Notification target is not a member of this business")
            elif not cfg.get("user_id") and cfg.get("target") not in (
                    None, "", "owner", "managers", "user"):
                bad("target", "Unknown notification target")
            elif cfg.get("target") == "user" and not cfg.get("user_id"):
                bad("user_id", "Choose who to notify")
        elif kind == "wait":
            mode = cfg.get("mode") or "delay"
            if mode == "delay":
                days, hours = cfg.get("days") or 0, cfg.get("hours") or 0
                if isinstance(days, (int, float)) \
                        and isinstance(hours, (int, float)) \
                        and days * 24 + hours <= 0:
                    bad("days", "Wait must be longer than zero")
            elif mode == "until":
                until = parse_datetime(cfg.get("until") or cfg.get("until_at"))
                if until is None:
                    bad("until", "Choose the date/time to wait until")
                elif until <= now():
                    bad("until", "Wait-until time is in the past — "
                                 "choose a future date/time")
            elif mode == "event":
                timeout = cfg.get("timeout") if isinstance(
                    cfg.get("timeout"), dict) else {}
                t_days = cfg.get("timeout_days", timeout.get("days")) or 0
                t_hours = cfg.get("timeout_hours", timeout.get("hours")) or 0
                if isinstance(t_days, (int, float)) \
                        and isinstance(t_hours, (int, float)) \
                        and t_days * 24 + t_hours <= 0:
                    bad("timeout_days",
                        "Set a timeout so contacts do not wait forever")
                if cfg.get("tag_id") and not _exists(
                        db, Tag, business_id, cfg["tag_id"]):
                    bad("tag_id", "Wait-for tag not found in this business")
                elif cfg.get("tag_name") and not _exists(
                        db, Tag, business_id, name=cfg["tag_name"]):
                    bad("tag_name", "Wait-for tag not found in this business")
                if cfg.get("classification") \
                        and cfg["classification"] not in CLASSIFICATIONS:
                    bad("classification", "Unknown reply classification")
                _validate_step_refs(db, business_id,
                                    cfg.get("event_steps") or [],
                                    here + ["event"], errors)
                _validate_step_refs(db, business_id,
                                    cfg.get("timeout_steps") or [],
                                    here + ["timeout"], errors)
        elif kind == "goal":
            if _conditions_empty(cfg.get("conditions")):
                bad("conditions",
                    "Add at least one goal condition (an empty goal would "
                    "exit everyone immediately)")
            _validate_condition_refs(
                db, business_id, cfg.get("conditions"),
                f"{base}.conditions", here, errors)
        elif kind == "end":
            pass
        elif kind == "webhook":
            if not cfg.get("url"):
                bad("url", "Enter the webhook URL")
        elif kind == "ai":
            action = cfg.get("action") or cfg.get("ai_action") or "summarize"
            if action not in ("summarize", "classify", "draft"):
                bad("action", "Unknown AI action")
            elif action == "draft" and not (
                    cfg.get("template_text") or cfg.get("goal")):
                bad("template_text",
                    "Give the AI a template text or a goal to draft from")
        elif kind == "branch":
            if _conditions_empty(cfg.get("conditions")):
                bad("conditions", "Add at least one condition to this split")
            _validate_condition_refs(
                db, business_id, cfg.get("conditions"),
                f"{base}.conditions", here, errors)
            if not (cfg.get("then_steps") or []) \
                    and not (cfg.get("else_steps") or []):
                bad("then_steps",
                    "Empty branch: add a step to the Yes or No column")
            _validate_step_refs(db, business_id, cfg.get("then_steps") or [],
                                here + ["then"], errors)
            _validate_step_refs(db, business_id, cfg.get("else_steps") or [],
                                here + ["else"], errors)


# ---------------------------------------------------------------- context
def _cb(db, business_id, context):
    cb_id = context.get("contact_business_id")
    if not cb_id:
        return None
    cb = db.get(ContactBusiness, cb_id)
    return cb if cb and cb.business_id == business_id and not cb.deleted_at else None


def _deal(db, business_id, context, cb=None):
    deal_id = context.get("deal_id")
    if deal_id:
        deal = db.get(Deal, deal_id)
        if deal and deal.business_id == business_id and not deal.deleted_at:
            return deal
    if cb:
        return (db.query(Deal).filter_by(business_id=business_id,
                                         contact_business_id=cb.id, status="open")
                .filter(Deal.deleted_at.is_(None))
                .order_by(Deal.updated_at.desc()).first())
    return None


def _field_value(db, business_id, context, field):
    cb = _cb(db, business_id, context)
    deal = _deal(db, business_id, context, cb)
    if field == "business_id":
        return business_id
    if field in ("classification", "reply_classification"):
        if context.get("classification"):
            return context["classification"]
        if cb:
            conv = (db.query(Conversation)
                    .filter_by(business_id=business_id,
                               contact_business_id=cb.id)
                    .filter(Conversation.deleted_at.is_(None),
                            Conversation.classification.isnot(None))
                    .order_by(Conversation.last_message_at.desc(),
                              Conversation.created_at.desc()).first())
            return conv.classification if conv else None
        return None
    if field in ("tag_id", "tag", "tags"):
        if not cb:
            return []
        rows = db.query(ContactTag).filter_by(contact_business_id=cb.id).all()
        if field == "tag_id":
            return [r.tag_id for r in rows]
        return [t.name for t in db.query(Tag).filter(
            Tag.id.in_([r.tag_id for r in rows] or ["-"])).all()]
    if field in ("list_id", "list", "lists"):
        if not cb:
            return []
        rows = db.query(ContactListMember).filter_by(contact_business_id=cb.id).all()
        if field == "list_id":
            return [r.list_id for r in rows]
        return [l.name for l in db.query(ContactList).filter(
            ContactList.id.in_([r.list_id for r in rows] or ["-"])).all()]
    if field.startswith("custom."):
        if not cb:
            return None
        key = field.split(".", 1)[1]
        cf = db.query(CustomField).filter_by(business_id=business_id, key=key).first()
        if not cf:
            return None
        row = db.query(CustomFieldValue).filter_by(
            contact_business_id=cb.id, custom_field_id=cf.id).first()
        if not row:
            return None
        try:
            return json.loads(row.value)
        except (TypeError, ValueError):
            return row.value
    if cb and field in ("lifecycle_stage", "lifecycle", "lead_score", "score",
                        "email_status", "consent_status", "source",
                        "owner_user_id", "company_id"):
        attr = {"lifecycle": "lifecycle_stage", "score": "lead_score"}.get(field, field)
        return getattr(cb, attr, None)
    if cb and cb.contact and field in ("country", "city", "language", "email"):
        return getattr(cb.contact, field, None)
    if deal and field in ("deal_status", "status", "pipeline_id", "stage_id",
                          "probability", "currency"):
        return getattr(deal, "status" if field == "deal_status" else field, None)
    if field in ("stage_name", "deal_stage") and deal:
        stage = db.get(PipelineStage, deal.stage_id)
        return stage.name if stage else None
    if field in ("product_id", "product", "product_owned", "product_owned_id"):
        ids = []
        if deal:
            ids += [i.product_id for i in db.query(DealLineItem).filter_by(deal_id=deal.id).all()
                    if i.product_id]
        if cb:
            # Owned = live subscription product or line item on a won deal.
            ids += [sub.product_id for sub in db.query(Subscription).filter_by(
                business_id=business_id, contact_business_id=cb.id).filter(
                Subscription.status.in_(["active", "trial", "past_due"]),
                Subscription.deleted_at.is_(None)).all() if sub.product_id]
            won_ids = [d.id for d in db.query(Deal).filter_by(
                business_id=business_id, contact_business_id=cb.id,
                status="won").filter(Deal.deleted_at.is_(None)).all()]
            if won_ids:
                ids += [i.product_id for i in db.query(DealLineItem).filter(
                    DealLineItem.deal_id.in_(won_ids)).all() if i.product_id]
        if context.get("subscription_id"):
            sub = db.get(Subscription, context["subscription_id"])
            if sub and sub.business_id == business_id and sub.product_id:
                ids.append(sub.product_id)
        if context.get("product_id"):
            ids.append(context["product_id"])
        ids = list(dict.fromkeys(ids))
        if field in ("product_id", "product_owned_id"):
            return ids
        return [p.name for p in db.query(Product).filter(
            Product.business_id == business_id,
            Product.id.in_(ids or ["-"])).all()]
    if field == "subscription_status":
        statuses = []
        if cb:
            statuses = [sub.status for sub in db.query(Subscription).filter_by(
                business_id=business_id, contact_business_id=cb.id).filter(
                Subscription.deleted_at.is_(None)).all()]
        if context.get("subscription_id"):
            sub = db.get(Subscription, context["subscription_id"])
            if sub and sub.business_id == business_id:
                statuses.append(sub.status)
        return list(dict.fromkeys(statuses))
    if field in ("email_activity", "email_sent_count", "email_opened_count",
                 "email_clicked_count", "email_reply_count"):
        sends = []
        if cb:
            sends = db.query(EmailSend).filter_by(
                business_id=business_id, contact_business_id=cb.id).all()
        if field == "email_sent_count":
            return sum(1 for x in sends if x.status == "sent" or x.sent_at)
        if field == "email_opened_count":
            return sum(x.opened_count or 0 for x in sends)
        if field == "email_clicked_count":
            return sum(x.clicked_count or 0 for x in sends)
        if field == "email_reply_count":
            return sum(x.reply_count or 0 for x in sends)
        activity = set()
        for x in sends:
            if x.status == "sent" or x.sent_at:
                activity.add("sent")
            if x.opened_count:
                activity.add("opened")
            if x.clicked_count:
                activity.add("clicked")
            if x.replied_at or x.reply_count:
                activity.add("replied")
            if x.status in ("bounced", "failed", "queued"):
                activity.add(x.status)
        return sorted(activity)
    if field in ("deal_value_minor", "deal_value", "mrr_minor",
                 "one_time_minor") and deal:
        mrr = one = 0
        for i in db.query(DealLineItem).filter_by(deal_id=deal.id).all():
            net = round(i.quantity * i.unit_price_minor * (100 - i.discount_percent) / 100)
            if i.interval == "monthly":
                mrr += net
            elif i.interval == "yearly":
                mrr += round(net / 12)
            else:
                one += net
            one += i.setup_fee_minor
        return {"mrr_minor": mrr, "one_time_minor": one,
                "deal_value_minor": mrr * 12 + one,
                "deal_value": mrr * 12 + one}[field]
    return context.get(field)


def _compare(actual, op, expected):
    if op == "exists":
        return actual not in (None, "", [])
    if op == "not_exists":
        return actual in (None, "", [])
    if isinstance(actual, list):
        if op == "eq":
            return expected in actual
        if op == "ne":
            return expected not in actual
        if op == "contains":
            return expected in actual
        if op == "in":
            return bool(set(actual) & set(expected or []))
        return False
    try:
        if op == "eq":
            return actual == expected or str(actual) == str(expected)
        if op == "ne":
            return not (actual == expected or str(actual) == str(expected))
        if op == "gt":
            return float(actual) > float(expected)
        if op == "gte":
            return float(actual) >= float(expected)
        if op == "lt":
            return float(actual) < float(expected)
        if op == "lte":
            return float(actual) <= float(expected)
        if op == "contains":
            return str(expected).lower() in str(actual or "").lower()
        if op == "in":
            return actual in (expected or []) or str(actual) in [str(v) for v in expected or []]
    except (TypeError, ValueError):
        return False
    return False


def evaluate_conditions(db, business_id, context, conditions):
    """AND/OR rows + nested groups: {match, conditions[], groups[]}.
    Empty conditions match (entry gate); goal/branch emptiness is a
    publish-validation error, not an evaluation special case."""
    conditions = conditions or {}
    if not isinstance(conditions, dict):
        return False
    results = []
    for c in conditions.get("conditions") or []:
        if not isinstance(c, dict):
            continue
        if c.get("field"):
            results.append(_compare(
                _field_value(db, business_id, context, c["field"]),
                c.get("op", "eq"), c.get("value")))
        elif "conditions" in c or "groups" in c:
            if not _conditions_empty(c):
                results.append(evaluate_conditions(db, business_id, context, c))
    for group in conditions.get("groups") or []:
        if isinstance(group, dict) and not _conditions_empty(group):
            results.append(evaluate_conditions(db, business_id, context, group))
    if not results:
        return True
    return any(results) if conditions.get("match") == "any" else all(results)


def _trigger_config_matches(cfg, context):
    for key in ("tag_id", "list_id", "form_id", "pipeline_id", "stage_id",
                "from_stage_id", "to_stage_id", "classification", "product_id",
                "sequence_id", "campaign_id", "lifecycle_stage"):
        if cfg.get(key) and str(cfg[key]) != str(context.get(key)):
            return False
    # Name pickers store id+name; the id check above is authoritative, and
    # many event contexts carry only the id, so only enforce a name when
    # no id was configured for it.
    for name_key, id_key in (("tag_name", "tag_id"), ("list_name", "list_id"),
                             ("form_name", "form_id"),
                             ("stage_name", "stage_id")):
        if cfg.get(name_key) and not cfg.get(id_key) \
                and cfg[name_key] != context.get(name_key):
            return False
    if cfg.get("event_name") and cfg["event_name"] != context.get("event_name"):
        return False
    return True


def _trigger_matches(automation, context, event_type=None):
    """Any-of multi-trigger match; legacy single trigger unchanged."""
    for item in automation_triggers(automation):
        if event_type is not None and item["trigger_type"] != event_type:
            continue
        if _trigger_config_matches(item["trigger_config"], context):
            return True
    return False


def _reentry_ok(db, automation, context):
    cb_id, deal_id = context.get("contact_business_id"), context.get("deal_id")
    if automation.reentry_policy == "always" or not (cb_id or deal_id):
        return True
    q = db.query(AutomationEnrollment).filter_by(automation_id=automation.id)
    q = q.filter(AutomationEnrollment.contact_business_id == cb_id) if cb_id \
        else q.filter(AutomationEnrollment.deal_id == deal_id)
    prior = q.order_by(AutomationEnrollment.enrolled_at.desc()).first()
    if not prior:
        return True
    if automation.reentry_policy == "once":
        return False
    if automation.reentry_policy == "cooldown":
        enrolled = aware(prior.enrolled_at)
        return not enrolled or enrolled <= now() - timedelta(days=automation.cooldown_days or 0)
    return True


# ---------------------------------------------------------------- actions
class ActionError(Exception):
    pass


def _timeline(db, business_id, cb, title, detail=None):
    if cb:
        db.add(TimelineEvent(business_id=business_id, contact_business_id=cb.id,
                             event_type="automation", title=title,
                             details=json.dumps(detail) if detail else None))


def _tag(db, business_id, cfg, create=False):
    tag = None
    if cfg.get("tag_id"):
        tag = db.query(Tag).filter_by(id=cfg["tag_id"], business_id=business_id).first()
    elif cfg.get("tag_name"):
        tag = db.query(Tag).filter_by(business_id=business_id, name=cfg["tag_name"]).first()
        if not tag and create:
            tag = Tag(business_id=business_id, name=str(cfg["tag_name"])[:120])
            db.add(tag); db.flush()
    if not tag:
        raise ActionError("Tag not found in this business")
    return tag


def _list(db, business_id, cfg, create=False):
    row = None
    if cfg.get("list_id"):
        row = db.query(ContactList).filter_by(id=cfg["list_id"], business_id=business_id).first()
    elif cfg.get("list_name"):
        row = db.query(ContactList).filter_by(business_id=business_id, name=cfg["list_name"]).first()
        if not row and create:
            row = ContactList(business_id=business_id, name=str(cfg["list_name"])[:160])
            db.add(row); db.flush()
    if not row:
        raise ActionError("List not found in this business")
    return row


def _require_cb(db, business_id, context):
    cb = _cb(db, business_id, context)
    if not cb:
        raise ActionError("No contact in automation context")
    return cb


def _move_deal(db, business_id, deal, cfg, actor_id, depth):
    stage = None
    if cfg.get("stage_id"):
        stage = db.query(PipelineStage).filter_by(
            id=cfg["stage_id"], business_id=business_id, pipeline_id=deal.pipeline_id).first()
    elif cfg.get("stage_name"):
        stage = db.query(PipelineStage).filter_by(
            business_id=business_id, pipeline_id=deal.pipeline_id,
            name=cfg["stage_name"]).first()
    if not stage:
        raise ActionError("Target stage not found in deal pipeline")
    if stage.is_lost:
        raise ActionError("Automation cannot move a deal to Lost without an exit reason")
    if stage.id == deal.stage_id:
        return {"deal_id": deal.id, "stage": stage.name, "unchanged": True}
    current = db.get(PipelineStage, deal.stage_id)
    entered = aware(deal.stage_entered_at)
    db.add(DealStageHistory(
        business_id=business_id, deal_id=deal.id, pipeline_id=deal.pipeline_id,
        from_stage_id=current.id if current else None, to_stage_id=stage.id,
        from_stage_name=current.name if current else None, to_stage_name=stage.name,
        actor_user_id=actor_id,
        duration_seconds=int((now() - entered).total_seconds()) if entered else None,
        note="Automation"))
    deal.stage_id = stage.id
    deal.stage_entered_at = now()
    deal.probability = stage.probability
    if stage.is_won:
        deal.status = "won"; deal.won_at = now(); deal.probability = 100
        deal.payment_status = getattr(deal, "payment_status", None) or "unpaid"
        deal.project_status = "pending_setup"
        if any(i.interval in ("monthly", "yearly") for i in deal.line_items):
            deal.subscription_status = "pending_setup"
        sync_deal_payment_status(db, deal, actor_id)
    elif deal.status in ("won", "lost", "disqualified", "archived"):
        if deal.status == "won":
            reverse_deal_payment(db, deal, actor_id,
                                 reason="Deal moved out of Won")
        deal.status = "open"; deal.won_at = None
    db.flush()
    emit_event(db, business_id, "deal_stage_changed",
               {"contact_business_id": deal.contact_business_id, "deal_id": deal.id,
                "pipeline_id": deal.pipeline_id, "stage_id": stage.id,
                "stage_name": stage.name, "_depth": depth + 1},
               event_key=f"auto-move:{deal.id}:{stage.id}:{uuid.uuid4()}", actor_id=actor_id)
    if stage.is_won:
        emit_event(db, business_id, "deal_won",
                   {"contact_business_id": deal.contact_business_id, "deal_id": deal.id,
                    "_depth": depth + 1},
                   event_key=f"auto-won:{deal.id}:{uuid.uuid4()}", actor_id=actor_id)
    return {"deal_id": deal.id, "stage": stage.name}


def _ssrf_check(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ActionError("Webhook URL must be http(s) with a host")
    if get_settings().automation_allow_private_webhooks:
        return
    host = parsed.hostname.lower()
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        raise ActionError("Webhook URL blocked by SSRF guard (private host)")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ActionError("Webhook host could not be resolved")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved \
                or ip.is_multicast or ip.is_unspecified:
            raise ActionError("Webhook URL blocked by SSRF guard (private IP)")


def default_webhook_sender(url, payload, headers):
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=10) as response:
        return {"status": response.status}


# Injectable for tests.
WEBHOOK_SENDER = default_webhook_sender


def _execute_action(db, automation, run, step, context, actor_id, depth):
    business_id = automation.business_id
    cfg = step.get("config") or {}
    kind = step["type"]
    cb = _cb(db, business_id, context)
    deal = _deal(db, business_id, context, cb)

    if kind in ("add_tag", "remove_tag"):
        cb = _require_cb(db, business_id, context)
        tag = _tag(db, business_id, cfg, create=(kind == "add_tag"))
        existing = db.query(ContactTag).filter_by(
            contact_business_id=cb.id, tag_id=tag.id).first()
        if kind == "add_tag" and not existing:
            db.add(ContactTag(business_id=business_id, contact_business_id=cb.id, tag_id=tag.id))
            db.flush()
            emit_event(db, business_id, "tag_added",
                       {"contact_business_id": cb.id, "tag_id": tag.id,
                        "tag_name": tag.name, "_depth": depth + 1},
                       event_key=f"auto-tag:{cb.id}:{tag.id}:{uuid.uuid4()}", actor_id=actor_id)
        if kind == "remove_tag" and existing:
            db.delete(existing)
        return {"tag": tag.name}
    if kind in ("add_list", "remove_list"):
        cb = _require_cb(db, business_id, context)
        row = _list(db, business_id, cfg, create=(kind == "add_list"))
        existing = db.query(ContactListMember).filter_by(
            contact_business_id=cb.id, list_id=row.id).first()
        if kind == "add_list" and not existing:
            db.add(ContactListMember(business_id=business_id,
                                     contact_business_id=cb.id, list_id=row.id))
            db.flush()
            emit_event(db, business_id, "list_added",
                       {"contact_business_id": cb.id, "list_id": row.id,
                        "_depth": depth + 1},
                       event_key=f"auto-list:{cb.id}:{row.id}:{uuid.uuid4()}", actor_id=actor_id)
        if kind == "remove_list" and existing:
            db.delete(existing)
        return {"list": row.name}
    if kind == "update_lifecycle":
        cb = _require_cb(db, business_id, context)
        old = cb.lifecycle_stage
        cb.lifecycle_stage = str(cfg.get("lifecycle_stage") or cfg.get("value") or "lead")[:30]
        db.flush()
        if old != cb.lifecycle_stage:
            emit_event(db, business_id, "lifecycle_changed",
                       {"contact_business_id": cb.id, "lifecycle_stage": cb.lifecycle_stage,
                        "_depth": depth + 1},
                       event_key=f"auto-lifecycle:{cb.id}:{uuid.uuid4()}", actor_id=actor_id)
        return {"lifecycle_stage": cb.lifecycle_stage}
    if kind == "update_score":
        cb = _require_cb(db, business_id, context)
        if cfg.get("score") is not None:
            cb.lead_score = int(cfg["score"])
        else:
            cb.lead_score = int(cb.lead_score or 0) + int(cfg.get("delta") or 0)
        cb.lead_score = max(0, min(100, cb.lead_score))
        return {"lead_score": cb.lead_score}
    if kind == "assign_owner":
        user_id = cfg.get("user_id") or cfg.get("owner_user_id")
        if not user_id or not db.query(Membership).filter_by(
                business_id=business_id, user_id=user_id).first():
            raise ActionError("Owner is not a member of this business")
        if deal:
            deal.owner_user_id = user_id
        if cb:
            cb.owner_user_id = user_id
        if not deal and not cb:
            raise ActionError("No contact/deal to assign")
        return {"owner_user_id": user_id}
    if kind == "update_custom_field":
        cb = _require_cb(db, business_id, context)
        cf = None
        if cfg.get("custom_field_id"):
            cf = db.query(CustomField).filter_by(id=cfg["custom_field_id"],
                                                 business_id=business_id).first()
        elif cfg.get("key"):
            cf = db.query(CustomField).filter_by(business_id=business_id, key=cfg["key"]).first()
        if not cf:
            raise ActionError("Custom field not found in this business")
        row = db.query(CustomFieldValue).filter_by(
            contact_business_id=cb.id, custom_field_id=cf.id).first()
        if row:
            row.value = json.dumps(cfg.get("value"))
        else:
            db.add(CustomFieldValue(business_id=business_id, contact_business_id=cb.id,
                                    custom_field_id=cf.id, value=json.dumps(cfg.get("value"))))
        return {"key": cf.key, "value": cfg.get("value")}
    if kind == "create_deal":
        cb = _require_cb(db, business_id, context)
        pipeline = None
        if cfg.get("pipeline_id"):
            pipeline = db.query(Pipeline).filter_by(id=cfg["pipeline_id"],
                                                    business_id=business_id).first()
        elif cfg.get("pipeline_name"):
            pipeline = db.query(Pipeline).filter_by(business_id=business_id,
                                                    name=cfg["pipeline_name"]).first()
        if not pipeline:
            pipeline = (db.query(Pipeline).filter_by(business_id=business_id, status="active")
                        .order_by(Pipeline.is_default.desc(), Pipeline.sort_order).first())
        if not pipeline or not pipeline.stages:
            raise ActionError("No pipeline with stages in this business")
        stage = None
        if cfg.get("stage_id"):
            stage = db.query(PipelineStage).filter_by(
                id=cfg["stage_id"], business_id=business_id, pipeline_id=pipeline.id).first()
        elif cfg.get("stage_name"):
            stage = db.query(PipelineStage).filter_by(
                business_id=business_id, pipeline_id=pipeline.id, name=cfg["stage_name"]).first()
        stage = stage or pipeline.stages[0]
        title = cfg.get("title") or f"Deal for {cb.contact.first_name if cb.contact else 'contact'}"
        deal = Deal(business_id=business_id, pipeline_id=pipeline.id, stage_id=stage.id,
                    contact_business_id=cb.id, company_id=cb.company_id,
                    owner_user_id=cfg.get("owner_user_id") or cb.owner_user_id or actor_id,
                    title=str(title)[:300], source="automation",
                    probability=stage.probability, stage_entered_at=now())
        db.add(deal); db.flush()
        db.add(DealStageHistory(business_id=business_id, deal_id=deal.id,
                                pipeline_id=pipeline.id, to_stage_id=stage.id,
                                to_stage_name=stage.name, actor_user_id=actor_id,
                                note="Automation"))
        context["deal_id"] = deal.id
        emit_event(db, business_id, "deal_created",
                   {"contact_business_id": cb.id, "deal_id": deal.id,
                    "pipeline_id": pipeline.id, "stage_id": stage.id, "_depth": depth + 1},
                   event_key=f"auto-deal:{deal.id}", actor_id=actor_id)
        return {"deal_id": deal.id, "stage": stage.name}
    if kind == "move_deal":
        if not deal:
            raise ActionError("No deal in automation context")
        return _move_deal(db, business_id, deal, cfg, actor_id, depth)
    if kind == "mark_deal_won":
        if not deal:
            raise ActionError("No deal in automation context")
        if deal.status == "won":
            return {"deal_id": deal.id, "status": "won", "unchanged": True}
        stage_cfg = dict(cfg)
        if not (cfg.get("stage_id") or cfg.get("stage_name")):
            won = (db.query(PipelineStage).filter_by(
                business_id=business_id, pipeline_id=deal.pipeline_id,
                is_won=True).order_by(PipelineStage.sort_order).first())
            if not won:
                raise ActionError("Deal pipeline has no Won stage")
            stage_cfg["stage_id"] = won.id
        result = _move_deal(db, business_id, deal, stage_cfg, actor_id, depth)
        if cfg.get("won_reason"):
            deal.won_reason = str(cfg["won_reason"])[:500]
        return {**result, "status": deal.status}
    if kind == "mark_deal_lost":
        if not deal:
            raise ActionError("No deal in automation context")
        if deal.status == "lost":
            return {"deal_id": deal.id, "status": "lost", "unchanged": True}
        reason = None
        if cfg.get("exit_reason_id"):
            reason = db.query(ExitReason).filter_by(
                id=cfg["exit_reason_id"], business_id=business_id).first()
        elif cfg.get("exit_reason_name"):
            reason = db.query(ExitReason).filter_by(
                business_id=business_id, name=cfg["exit_reason_name"]).first()
        category = cfg.get("exit_category") or cfg.get("category") \
            or (reason.category if reason else None)
        if (cfg.get("exit_reason_id") or cfg.get("exit_reason_name")) \
                and not reason:
            raise ActionError("Exit reason not found in this business")
        if not category or category not in EXIT_CATEGORIES:
            raise ActionError(
                "Marking a deal lost requires a valid exit reason/category")
        stage = db.get(PipelineStage, deal.stage_id)
        db.add(DealExit(
            business_id=business_id, deal_id=deal.id, exit_type="lost",
            exit_stage_id=deal.stage_id,
            exit_stage_name=stage.name if stage else None,
            reason_id=reason.id if reason else None,
            reason_name=reason.name if reason
            else category.replace("_", " ").title(),
            category=category, note=cfg.get("exit_note") or cfg.get("note"),
            competitor=cfg.get("competitor"), actor_user_id=actor_id))
        if deal.status == "won":
            reverse_deal_payment(db, deal, actor_id, reason="Deal lost")
        deal.status = "lost"
        deal.exit_reason_id = reason.id if reason else None
        deal.exit_category = category
        deal.exit_note = cfg.get("exit_note") or cfg.get("note")
        db.flush()
        emit_event(db, business_id, "deal_lost",
                   {"contact_business_id": deal.contact_business_id,
                    "deal_id": deal.id, "pipeline_id": deal.pipeline_id,
                    "stage_id": deal.stage_id, "exit_type": "lost",
                    "exit_category": category, "_depth": depth + 1},
                   event_key=f"auto-lost:{deal.id}:{uuid.uuid4()}",
                   actor_id=actor_id)
        return {"deal_id": deal.id, "status": "lost", "category": category}
    if kind == "create_next_action":
        # Phase 10: creates a real Task (standalone, linked to deal/contact),
        # keeping deal next_action/activity for board compatibility.
        from .project_service import create_task_record
        title = str(cfg.get("title") or "Follow up")[:300]
        due = now() + timedelta(days=float(cfg.get("due_in_days") or 1))
        target = cfg.get("user_id") or (deal.owner_user_id if deal else None) \
            or (cb.owner_user_id if cb else None) or actor_id
        if target and not db.query(Membership).filter_by(
                business_id=business_id, user_id=target).first():
            target = actor_id
        task = create_task_record(
            db, business_id, title=title, actor_id=actor_id,
            contact_business_id=cb.id if cb else None,
            company_id=(deal.company_id if deal else (cb.company_id if cb else None)),
            deal_id=deal.id if deal else None, due_at=due,
            priority=str(cfg.get("priority") or "normal"),
            assignee_ids=[target] if target else [], source="automation")
        if deal:
            deal.next_action = title
            deal.next_action_date = due
            db.add(DealActivity(business_id=business_id, deal_id=deal.id,
                                activity_type="task", title=title, due_at=due,
                                owner_user_id=target))
        if target and db.query(Membership).filter_by(business_id=business_id, user_id=target).first():
            from .notification_service import create_notification
            create_notification(db, business_id=business_id, user_id=target,
                                notification_type="automation_task", title=title,
                                body=f"Automation: {automation.name}",
                                entity_type="task", entity_id=task.id,
                                link_url="/projects")
        return {"title": title, "due_at": due.isoformat(), "task_id": task.id}
    if kind in ("send_email", "send_custom_email"):
        cb = _require_cb(db, business_id, context)
        if not cb.contact or not cb.contact.email:
            raise ActionError("Contact has no email")
        if kind == "send_custom_email" and not (
                cfg.get("subject")
                and (cfg.get("body_html") or cfg.get("body_text")
                     or cfg.get("design_json"))):
            raise ActionError("Custom email needs a subject and body")
        # Automations run business-wide: only shared templates, never a
        # user's private template. send_custom_email never uses a template.
        template = None
        if kind == "send_custom_email":
            pass
        elif cfg.get("template_id"):
            template = db.query(EmailTemplate).filter_by(
                id=cfg["template_id"], business_id=business_id,
                visibility="shared").filter(
                EmailTemplate.deleted_at.is_(None)).first()
        elif cfg.get("template_name"):
            template = db.query(EmailTemplate).filter_by(
                business_id=business_id, name=cfg["template_name"],
                visibility="shared").filter(
                EmailTemplate.deleted_at.is_(None)).first()
        if not template and not (cfg.get("subject") or cfg.get("body_html")
                                 or cfg.get("body_text") or cfg.get("design_json")):
            raise ActionError("Email template not found in this business")
        if cfg.get("design_json") and not template:
            # Block-editor custom email: recompile server-side; the queued
            # job carries compiled html/text exactly like other sends.
            from .email_design import DesignError, compile_design
            try:
                compiled = compile_design(cfg["design_json"])
            except DesignError as exc:
                raise ActionError(f"Email design is invalid: {exc}")
            cfg = {**cfg, "body_html": compiled["html"],
                   "body_text": compiled["text"]}
        account = None
        if cfg.get("sending_account_id"):
            account = db.query(SendingAccount).filter_by(
                id=cfg["sending_account_id"], business_id=business_id).first()
        if account is not None and account.email_identity_id:
            from .models import EmailIdentity
            ident = db.get(EmailIdentity, account.email_identity_id)
            if ident is not None and ident.is_system:
                raise ActionError("The system identity cannot send automation email")
        if not account:
            from .email_service import default_identity_account
            account = (default_identity_account(db, business_id, "transactional")
                       or default_identity_account(db, business_id, "campaign"))
        if not account:
            for candidate in (db.query(SendingAccount).filter_by(
                    business_id=business_id, is_active=True)
                    .order_by(SendingAccount.created_at).all()):
                if candidate.email_identity_id:
                    from .models import EmailIdentity
                    ident = db.get(EmailIdentity, candidate.email_identity_id)
                    if ident is not None and ident.is_system:
                        continue
                account = candidate
                break
        if not account:
            raise ActionError("No active sending account in this business")
        dedupe = f"automation:{run.id}:{step.get('_index')}:{cb.id}"
        send = db.query(EmailSend).filter_by(dedupe_key=dedupe).first()
        if not send:
            send = EmailSend(business_id=business_id, sending_account_id=account.id,
                             email_identity_id=account.email_identity_id,
                             contact_business_id=cb.id, to_email=cb.contact.email,
                             subject=(cfg.get("subject_override")
                                      or (template.subject if template
                                          else cfg.get("subject") or "")),
                             status="queued", dedupe_key=dedupe)
            db.add(send); db.flush()
            db.add(EmailJob(business_id=business_id, job_type="automation_email",
                            payload=json.dumps({"send_id": send.id,
                                                "template_id": template.id if template else None,
                                                # A chosen template is
                                                # authoritative: stale custom
                                                # subject/body left in config
                                                # must never override it.
                                                # Only an explicit
                                                # subject_override may.
                                                "subject": (cfg.get("subject_override")
                                                            if template
                                                            else cfg.get("subject")),
                                                "body_html": None if template else cfg.get("body_html"),
                                                "body_text": None if template else cfg.get("body_text"),
                                                "user_id": automation.created_by_user_id}),
                            dedupe_key=dedupe, status="pending", run_at=now()))
        return {"queued_send_id": send.id, "to": cb.contact.email}
    if kind in ("enroll_sequence", "stop_sequence"):
        cb = _require_cb(db, business_id, context)
        seq = None
        if cfg.get("sequence_id"):
            seq = db.query(EmailSequence).filter_by(id=cfg["sequence_id"],
                                                    business_id=business_id).first()
        elif cfg.get("sequence_name"):
            seq = db.query(EmailSequence).filter_by(business_id=business_id,
                                                    name=cfg["sequence_name"]).first()
        if kind == "stop_sequence" and not seq:
            rows = db.query(SequenceEnrollment).filter_by(
                business_id=business_id, contact_business_id=cb.id, status="active").all()
            for row in rows:
                row.status = "stopped"; row.stopped_reason = "automation"
            return {"stopped": len(rows)}
        if not seq:
            raise ActionError("Sequence not found in this business")
        enrollment = db.query(SequenceEnrollment).filter_by(
            sequence_id=seq.id, contact_business_id=cb.id).first()
        if kind == "stop_sequence":
            if enrollment and enrollment.status == "active":
                enrollment.status = "stopped"; enrollment.stopped_reason = "automation"
            return {"sequence": seq.name, "stopped": bool(enrollment)}
        if seq.status != "active":
            raise ActionError("Sequence is not active")
        if not enrollment:
            enrollment = SequenceEnrollment(business_id=business_id, sequence_id=seq.id,
                                            contact_business_id=cb.id, status="active",
                                            current_step_order=0, next_send_at=now())
            db.add(enrollment); db.flush()
        elif enrollment.status != "active":
            enrollment.status = "active"; enrollment.current_step_order = 0
            enrollment.next_send_at = now(); enrollment.stopped_reason = None
        dedupe = f"sequence:{enrollment.id}:0:{int(now().timestamp())}"
        if not db.query(EmailJob).filter_by(dedupe_key=dedupe).first():
            db.add(EmailJob(business_id=business_id, job_type="sequence_step",
                            payload=json.dumps({"enrollment_id": enrollment.id}),
                            dedupe_key=dedupe, status="pending", run_at=now()))
        return {"sequence": seq.name, "enrollment_id": enrollment.id}
    if kind == "notify":
        targets = []
        if cfg.get("user_id"):
            targets = [cfg["user_id"]]
        elif cfg.get("target") == "owner":
            targets = [(deal.owner_user_id if deal else None) or (cb.owner_user_id if cb else None) or actor_id]
        elif cfg.get("target") == "managers":
            targets = [m.user_id for m in db.query(Membership).filter_by(business_id=business_id).all()
                       if m.role in ("owner", "admin", "manager")]
        else:
            targets = [actor_id or (deal.owner_user_id if deal else None)
                       or (cb.owner_user_id if cb else None)]
        sent = 0
        for user_id in {t for t in targets if t}:
            if db.query(Membership).filter_by(business_id=business_id, user_id=user_id).first():
                from .notification_service import create_notification
                create_notification(
                    db, business_id=business_id, user_id=user_id,
                    notification_type="automation",
                    title=str(cfg.get("title") or automation.name),
                    body=str(cfg.get("body") or "") or None,
                    entity_type="deal" if deal else "contact",
                    entity_id=deal.id if deal else (cb.id if cb else None),
                    link_url="/pipeline" if deal else "/contacts")
                sent += 1
        if not sent:
            raise ActionError("No valid notification target in this business")
        return {"notified": sent}
    if kind == "webhook":
        url = str(cfg.get("url") or "")
        _ssrf_check(url)
        payload = {"automation_id": automation.id, "automation": automation.name,
                   "business_id": business_id, "run_id": run.id,
                   "trigger_type": run.trigger_type,
                   "contact_business_id": context.get("contact_business_id"),
                   "deal_id": context.get("deal_id"),
                   "payload": context.get("payload") or {}}
        secret = cfg.get("secret") or ""
        body = json.dumps(payload, sort_keys=True).encode()
        headers = {"X-CRM-Event": "automation.webhook",
                   "X-CRM-Signature": "sha256=" + hmac.new(
                       str(secret).encode(), body, hashlib.sha256).hexdigest()}
        result = WEBHOOK_SENDER(url, payload, headers)
        return {"url_host": urlparse(url).hostname, "result": result}
    if kind == "ai":
        # Phase 11: classify/summarize/draft only. Never auto-sends; a later
        # explicit send_email step in this automation is required to send.
        from . import ai_service
        action = str(cfg.get("action") or cfg.get("ai_action") or "summarize")
        try:
            if action == "classify":
                conv_id = context.get("conversation_id") or cfg.get("conversation_id")
                from .models import Conversation
                conv = db.query(Conversation).filter_by(
                    id=conv_id, business_id=business_id).first() if conv_id else None
                if not conv:
                    raise ActionError("AI classify needs a conversation in context")
                return {"ai_action": action,
                        **ai_service.classify_conversation(db, conv, actor_id, task="automation")}
            cb_req = _require_cb(db, business_id, context)
            if action == "draft":
                return {"ai_action": action, **ai_service.personalize(
                    db, business_id, actor_id, cb_req,
                    str(cfg.get("template_text") or ""),
                    str(cfg.get("goal") or "cold outreach"),
                    task="automation")}
            return {"ai_action": "summarize",
                    **ai_service.contact_summary(db, business_id, actor_id, cb_req, task="automation")}
        except ai_service.AiError as exc:
            raise ActionError(str(exc))
    raise ActionError(f"Unsupported action: {kind}")


# ---------------------------------------------------------------- engine
def _log_step(db, automation, run, index, step, status, detail=None, error=None, attempts=1):
    db.add(AutomationStepLog(
        business_id=automation.business_id, run_id=run.id, automation_id=automation.id,
        step_index=index, step_type=step.get("type", "unknown"), status=status,
        attempts=attempts, detail=json.dumps(detail) if detail is not None else None,
        error=error))
    db.flush()



def _goal_met(db, automation, context):
    """First goal node (anywhere in the steps tree) whose conditions hold.
    Goal nodes are global exit conditions, checked before every step."""
    for step, _path in _collect_steps(_json(automation.steps, [])):
        if step.get("type") != "goal":
            continue
        cfg = step.get("config") or {}
        if _conditions_empty(cfg.get("conditions")):
            continue
        if evaluate_conditions(db, automation.business_id, context,
                               cfg.get("conditions") or {}):
            return step
    return None


def _wait_timeout(cfg):
    timeout = cfg.get("timeout") if isinstance(cfg.get("timeout"), dict) else {}
    return timedelta(
        days=float(cfg.get("timeout_days", timeout.get("days")) or 0),
        hours=float(cfg.get("timeout_hours", timeout.get("hours")) or 0))


def execute_run(db, automation, enrollment, run, actor_id=None):
    """Execute queued steps until completion, wait, or failure. Caller commits."""
    context = _json(run.context, {})
    depth = int(context.get("_depth") or 0)
    queue = context.get("_queue")
    if queue is None:
        queue = [dict(s, _index=i) for i, s in enumerate(_json(automation.steps, []))]
    executed = int(context.get("_executed") or 0)
    run.status = "running"
    if enrollment:
        enrollment.status = "active"; enrollment.due_at = None

    def finish(status, exit_reason=None):
        run.status = status; run.finished_at = now()
        context["_queue"] = queue; context["_executed"] = executed
        context.pop("_wait", None)
        if exit_reason:
            context["_exit_reason"] = exit_reason
        run.context = json.dumps(context)
        if enrollment and not run.dry_run:
            enrollment.status = "completed"; enrollment.completed_at = now()
            enrollment.due_at = None; enrollment.context = json.dumps(context)
        _timeline(db, automation.business_id,
                  _cb(db, automation.business_id, context),
                  f"Automation {exit_reason or status}: {automation.name}",
                  {"run_id": run.id})
        return run

    while queue:
        # Goal/exit: checked before every step.
        goal_step = _goal_met(db, automation, context)
        if goal_step is not None:
            nxt = queue[0]
            _log_step(db, automation, run, int(nxt.get("_index") or executed),
                      goal_step, "completed",
                      {"goal_met": True, "before_step": nxt.get("type")})
            return finish("goal_met", "goal_met")
        if executed >= MAX_STEPS:
            run.status = "failed"; run.error = f"Loop protection: max {MAX_STEPS} steps"
            run.finished_at = now()
            if enrollment:
                enrollment.status = "failed"; enrollment.completed_at = now()
            context["_queue"] = queue; context["_executed"] = executed
            run.context = json.dumps(context)
            if enrollment:
                enrollment.context = json.dumps(context)
            return run
        step = queue.pop(0)
        index = int(step.get("_index") or executed)
        cfg = step.get("config") or {}
        executed += 1

        if step["type"] == "wait":
            mode = cfg.get("mode") or "delay"
            if mode == "until":
                due = parse_datetime(cfg.get("until") or cfg.get("until_at"))
                if due is None:
                    _log_step(db, automation, run, index, step, "failed",
                              error="Wait-until date/time is invalid")
                    run.status = "failed"
                    run.error = "Wait-until date/time is invalid"
                    run.finished_at = now()
                    context["_queue"] = queue; context["_executed"] = executed
                    run.context = json.dumps(context)
                    if enrollment:
                        enrollment.status = "failed"
                        enrollment.completed_at = now()
                        enrollment.context = json.dumps(context)
                    return run
                if due <= now():
                    _log_step(db, automation, run, index, step, "completed",
                              {"mode": "until", "until": due.isoformat(),
                               "already_due": True})
                    continue
                wait_spec = {"mode": "until", "until": due.isoformat()}
            elif mode == "event":
                due = now() + _wait_timeout(cfg)
                wait_spec = {
                    "mode": "event",
                    "event": WAIT_EVENTS.get(cfg.get("event") or "",
                                             cfg.get("event")),
                    "tag_id": cfg.get("tag_id"), "tag_name": cfg.get("tag_name"),
                    "classification": cfg.get("classification"),
                    "timeout_at": due.isoformat(),
                    "event_steps": cfg.get("event_steps") or [],
                    "timeout_steps": cfg.get("timeout_steps") or [],
                    "step_index": index,
                }
            else:
                delay = timedelta(days=float(cfg.get("days") or 0),
                                  hours=float(cfg.get("hours") or 0))
                due = now() + delay
                wait_spec = {"mode": "delay"}
            _log_step(db, automation, run, index, step, "waiting",
                      {"mode": mode, "due_at": due.isoformat(),
                       "event": wait_spec.get("event"),
                       "days": cfg.get("days") or 0,
                       "hours": cfg.get("hours") or 0})
            context["_queue"] = queue; context["_executed"] = executed
            context["_wait"] = wait_spec
            run.context = json.dumps(context); run.status = "waiting"
            if enrollment:
                enrollment.status = "waiting"; enrollment.due_at = due
                enrollment.current_step_index = index + 1
                enrollment.context = json.dumps(context)
            return run

        if step["type"] == "goal":
            # Reached the goal checkpoint without the pre-step check firing:
            # goal not met yet, keep going (it stays armed for later steps).
            _log_step(db, automation, run, index, step,
                      "would_do" if run.dry_run else "completed",
                      {"goal_met": False})
            continue

        if step["type"] == "end":
            _log_step(db, automation, run, index, step,
                      "would_do" if run.dry_run else "completed",
                      {"ended": True})
            return finish("dry_run" if run.dry_run else "completed", "ended")

        if step["type"] == "branch":
            matched = evaluate_conditions(db, automation.business_id, context,
                                          cfg.get("conditions") or {})
            branch_steps = cfg.get("then_steps") if matched else cfg.get("else_steps")
            _log_step(db, automation, run, index, step, "completed",
                      {"matched": matched, "branch": "then" if matched else "else",
                       "steps": len(branch_steps or [])})
            queue = [dict(s, _index=index) for s in (branch_steps or [])] + queue
            continue

        if run.dry_run:
            _log_step(db, automation, run, index, step, "would_do",
                      {"config_keys": sorted(cfg.keys())})
            continue

        attempts, last_error, detail = 0, None, None
        while attempts < 2:  # retry once
            attempts += 1
            try:
                detail = _execute_action(db, automation, run, step, context, actor_id, depth)
                last_error = None
                break
            except Exception as exc:  # noqa: BLE001 - logged, run fails cleanly
                last_error = str(exc)[:1000]
                db.flush()
        if last_error:
            log_system_event(db, level="error", source="automation",
                             message=f"Automation '{automation.name}' step "
                                     f"{step.get('type')} failed: {last_error}",
                             business_id=automation.business_id,
                             context={"automation_id": automation.id,
                                      "run_id": run.id, "step_index": index,
                                      "step_type": step.get("type")})
            _log_step(db, automation, run, index, step, "failed",
                      detail, error=last_error, attempts=attempts)
            run.status = "failed"; run.error = last_error; run.finished_at = now()
            context["_queue"] = queue; context["_executed"] = executed
            run.context = json.dumps(context)
            if enrollment:
                enrollment.status = "failed"; enrollment.completed_at = now()
                enrollment.context = json.dumps(context)
            _timeline(db, automation.business_id, _cb(db, automation.business_id, context),
                      f"Automation failed: {automation.name}", {"error": last_error})
            return run
        _log_step(db, automation, run, index, step, "completed", detail, attempts=attempts)
        if enrollment:
            enrollment.current_step_index = index + 1

    if _goal_met(db, automation, context) is not None:
        _log_step(db, automation, run, executed,
                  {"type": "goal", "config": {}}, "completed",
                  {"goal_met": True, "before_step": None})
        return finish("goal_met", "goal_met")
    return finish("dry_run" if run.dry_run else "completed")


def enroll(db, automation, context, event_key, actor_id=None, dry_run=False,
           force=False):
    """Create enrollment+run (idempotent by event_key) and execute."""
    existing = db.query(AutomationRun).filter_by(
        automation_id=automation.id, event_key=event_key).first()
    if existing:
        return existing
    if not dry_run and not force and not _reentry_ok(db, automation, context):
        run = AutomationRun(
            business_id=automation.business_id, automation_id=automation.id,
            contact_business_id=context.get("contact_business_id"),
            deal_id=context.get("deal_id"), trigger_type=automation.trigger_type,
            event_key=event_key, status="skipped", context=json.dumps(context),
            error="Re-entry policy", finished_at=now())
        db.add(run); db.flush()
        return run
    enrollment = None
    if not dry_run:
        enrollment = AutomationEnrollment(
            business_id=automation.business_id, automation_id=automation.id,
            contact_business_id=context.get("contact_business_id"),
            deal_id=context.get("deal_id"), status="active",
            context=json.dumps(context))
        db.add(enrollment); db.flush()
    run = AutomationRun(
        business_id=automation.business_id, automation_id=automation.id,
        enrollment_id=enrollment.id if enrollment else None,
        contact_business_id=context.get("contact_business_id"),
        deal_id=context.get("deal_id"), trigger_type=automation.trigger_type,
        event_key=event_key, status="running", dry_run=dry_run,
        context=json.dumps(context))
    db.add(run); db.flush()
    return execute_run(db, automation, enrollment, run, actor_id=actor_id)



def _resume_waiting(db, business_id, event_type, context, actor_id=None):
    """Resume enrollments waiting for this event (Phase B wait-for-event).
    Matches business + contact (or deal) + optional tag/classification.
    The event column steps run first, then the steps after the wait."""
    if event_type not in WAIT_EVENTS.values():
        return []
    rows = (db.query(AutomationEnrollment)
            .filter_by(business_id=business_id, status="waiting").all())
    resumed = []
    for enrollment in rows:
        ctx = _json(enrollment.context, {})
        wait = ctx.get("_wait") or {}
        if wait.get("mode") != "event" or wait.get("event") != event_type:
            continue
        if enrollment.contact_business_id and context.get("contact_business_id") \
                and enrollment.contact_business_id != context["contact_business_id"]:
            continue
        if not enrollment.contact_business_id and enrollment.deal_id \
                and context.get("deal_id") \
                and enrollment.deal_id != context["deal_id"]:
            continue
        if not (enrollment.contact_business_id or enrollment.deal_id):
            continue
        if wait.get("tag_id") and str(wait["tag_id"]) != str(context.get("tag_id")):
            continue
        if wait.get("tag_name") and wait["tag_name"] != context.get("tag_name"):
            # Tag events from some callers carry only tag_id: resolve name.
            tag = db.query(Tag).filter_by(
                id=context.get("tag_id") or "-", business_id=business_id).first()
            if not tag or tag.name != wait["tag_name"]:
                continue
        if wait.get("classification") \
                and wait["classification"] != context.get("classification"):
            continue
        automation = db.get(Automation, enrollment.automation_id)
        if not automation or automation.deleted_at \
                or automation.status == "paused":
            continue
        run = (db.query(AutomationRun).filter_by(enrollment_id=enrollment.id,
                                                 status="waiting")
               .order_by(AutomationRun.started_at.desc()).first())
        if not run:
            continue
        run_ctx = _json(run.context, {})
        for key, value in context.items():
            if not key.startswith("_") and value is not None:
                run_ctx[key] = value
        run_ctx["_depth"] = max(int(run_ctx.get("_depth") or 0),
                                int(context.get("_depth") or 0))
        index = int(wait.get("step_index") or 0)
        run_ctx["_queue"] = [dict(step, _index=index)
                             for step in wait.get("event_steps") or []] \
            + (run_ctx.get("_queue") or [])
        run_ctx.pop("_wait", None)
        run.context = json.dumps(run_ctx)
        _log_step(db, automation, run, index, {"type": "wait", "config": {}},
                  "completed", {"mode": "event", "event": event_type,
                                "outcome": "event"})
        resumed.append(execute_run(db, automation, enrollment, run,
                                   actor_id=actor_id))
    return resumed

def emit_event(db, business_id, event_type, context=None, event_key=None,
               actor_id=None):
    """Fire active automations for an event. Caller commits. Returns runs."""
    context = dict(context or {})
    if int(context.get("_depth") or 0) > MAX_DEPTH:
        return []
    # Phase 12: mirror mapped internal events to outgoing webhooks (same txn).
    try:
        from .api_service import INTERNAL_TO_WEBHOOK, queue_webhook_event
        _wh = INTERNAL_TO_WEBHOOK.get(event_type)
        if _wh:
            _data = {k: v for k, v in context.items() if not k.startswith("_")}
            queue_webhook_event(db, business_id, _wh, _data,
                                event_id=f"{_wh}:{event_key}" if event_key else None)
    except Exception as exc:
        # webhook queueing must never break the originating action
        log_warning(db, source="automation",
                    message=f"Outgoing webhook queueing failed for "
                            f"{event_type}: {exc}",
                    exc=exc, business_id=business_id,
                    context={"event_type": event_type})
    event_key = event_key or f"{event_type}:{uuid.uuid4()}"
    # Wait-for-event enrollments resume first, then fresh triggers fire.
    runs = _resume_waiting(db, business_id, event_type, context,
                           actor_id=actor_id)
    # Multi-trigger: any-of list lives in trigger_config JSON, so match in
    # Python over this business's active automations (primary trigger_type
    # column alone would miss secondary triggers).
    automations = (db.query(Automation).filter_by(
        business_id=business_id, status="active")
        .filter(Automation.deleted_at.is_(None)).all())
    for automation in automations:
        if not _trigger_matches(automation, context, event_type):
            continue
        if not evaluate_conditions(db, business_id, context,
                                   _json(automation.conditions, {})):
            continue
        runs.append(enroll(db, automation, context, event_key, actor_id=actor_id))
    return runs


def process_due_automations(db, at=None, limit=100):
    """Resume waiting enrollments whose delay elapsed. Caller commits."""
    at = at or now()
    rows = (db.query(AutomationEnrollment)
            .filter(AutomationEnrollment.status == "waiting",
                    AutomationEnrollment.due_at.isnot(None),
                    AutomationEnrollment.due_at <= at)
            .order_by(AutomationEnrollment.due_at).limit(limit).all())
    results = []
    for enrollment in rows:
        automation = db.get(Automation, enrollment.automation_id)
        if not automation or automation.deleted_at:
            enrollment.status = "stopped"; continue
        if automation.status == "paused":
            continue
        run = (db.query(AutomationRun).filter_by(enrollment_id=enrollment.id,
                                                 status="waiting")
               .order_by(AutomationRun.started_at.desc()).first())
        if not run:
            enrollment.status = "failed"; continue
        run_ctx = _json(run.context, {})
        wait = run_ctx.get("_wait") or {}
        if wait.get("mode") == "event":
            # Timeout elapsed with no matching event: timeout column first,
            # then the steps after the wait (merge back).
            index = int(wait.get("step_index") or 0)
            run_ctx["_queue"] = [dict(step, _index=index)
                                 for step in wait.get("timeout_steps") or []] \
                + (run_ctx.get("_queue") or [])
            run_ctx.pop("_wait", None)
            run.context = json.dumps(run_ctx)
            _log_step(db, automation, run, index,
                      {"type": "wait", "config": {}}, "completed",
                      {"mode": "event", "event": wait.get("event"),
                       "outcome": "timeout"})
        execute_run(db, automation, enrollment, run)
        results.append({"enrollment_id": enrollment.id, "run_id": run.id,
                        "status": run.status})
    return results


def run_scheduled_scans(db, at=None):
    """Trial/renewal/overdue/no-reply scans. Dedupe keys make re-scans safe.
    Multi-trigger automations scan once per scheduled trigger entry."""
    at = at or now()
    results = []
    automations = (db.query(Automation)
                   .filter(Automation.status == "active",
                           Automation.deleted_at.is_(None)).all())
    for automation in automations:
        for item in automation_triggers(automation):
            if item["trigger_type"] not in SCHEDULED_TRIGGERS:
                continue
            trigger_type = item["trigger_type"]
            cfg = item["trigger_config"]
            days = int(cfg.get("days_before") or cfg.get("days") or 3)
            candidates = []  # (context, event_key)
            if trigger_type == "trial_ending":
                horizon = at + timedelta(days=days)
                for sub in db.query(Subscription).filter_by(
                        business_id=automation.business_id, status="trial").filter(
                        Subscription.trial_end_at.isnot(None),
                        Subscription.trial_end_at > at,
                        Subscription.trial_end_at <= horizon,
                        Subscription.deleted_at.is_(None)).all():
                    candidates.append((
                        {"contact_business_id": sub.contact_business_id,
                         "deal_id": sub.deal_id, "subscription_id": sub.id,
                         "product_id": sub.product_id},
                        f"trial_ending:{sub.id}:{aware(sub.trial_end_at).date()}"))
            elif trigger_type == "renewal_due":
                horizon = at + timedelta(days=days)
                for sub in db.query(Subscription).filter_by(
                        business_id=automation.business_id, status="active").filter(
                        Subscription.next_billing_at.isnot(None),
                        Subscription.next_billing_at > at,
                        Subscription.next_billing_at <= horizon,
                        Subscription.deleted_at.is_(None)).all():
                    candidates.append((
                        {"contact_business_id": sub.contact_business_id,
                         "deal_id": sub.deal_id, "subscription_id": sub.id,
                         "product_id": sub.product_id},
                        f"renewal_due:{sub.id}:{aware(sub.next_billing_at).date()}"))
            elif trigger_type == "invoice_overdue":
                for inv in db.query(Invoice).filter_by(
                        business_id=automation.business_id).filter(
                        Invoice.status.in_(["sent", "partially_paid", "overdue"]),
                        Invoice.due_date.isnot(None), Invoice.due_date < at,
                        Invoice.deleted_at.is_(None)).all():
                    if inv.amount_paid_minor >= inv.total_minor:
                        continue
                    candidates.append((
                        {"contact_business_id": inv.contact_business_id,
                         "deal_id": inv.deal_id, "invoice_id": inv.id,
                         "subscription_id": inv.subscription_id},
                        f"invoice_overdue:{inv.id}:{aware(inv.due_date).date()}"))
            elif trigger_type == "no_reply":
                cutoff = at - timedelta(days=days)
                for send in db.query(EmailSend).filter_by(
                        business_id=automation.business_id, status="sent").filter(
                        EmailSend.sent_at.isnot(None), EmailSend.sent_at <= cutoff,
                        EmailSend.replied_at.is_(None)).limit(500).all():
                    if not send.contact_business_id:
                        continue
                    candidates.append((
                        {"contact_business_id": send.contact_business_id,
                         "email_send_id": send.id, "sequence_id": send.sequence_id,
                         "campaign_id": send.campaign_id},
                        f"no_reply:{send.id}:{days}d"))
            for context, event_key in candidates:
                if not _trigger_config_matches(cfg, context):
                    continue
                if not evaluate_conditions(db, automation.business_id, context,
                                           _json(automation.conditions, {})):
                    continue
                run = enroll(db, automation, context, event_key)
                results.append({"automation_id": automation.id, "run_id": run.id,
                                "status": run.status, "trigger": trigger_type})
    return results



# ---------------------------------------------------------------- templates
def automation_templates():
    """Built-in draft templates (cloned per business; never auto-active)."""
    return [
        {"key": "positive_reply", "name": "Positive reply → move + notify",
         "description": "Interested reply: move deal to Interested, tag, notify owner, follow-up task.",
         "trigger_type": "reply_received", "trigger_config": {"classification": "interested"},
         "conditions": {"match": "all", "conditions": []},
         "steps": [
             {"type": "move_deal", "config": {"stage_name": "Interested"}},
             {"type": "add_tag", "config": {"tag_name": "Positive reply"}},
             {"type": "create_next_action", "config": {"title": "Reply to positive response", "due_in_days": 0}},
             {"type": "notify", "config": {"target": "owner", "title": "Positive reply received"}}],
         "reentry_policy": "cooldown", "cooldown_days": 7},
        {"key": "deal_won_onboarding", "name": "Deal won → onboarding",
         "description": "Tag customer, set lifecycle, notify owner to create finance/project, welcome email step.",
         "trigger_type": "deal_won", "trigger_config": {},
         "conditions": {"match": "all", "conditions": []},
         "steps": [
             {"type": "update_lifecycle", "config": {"lifecycle_stage": "customer"}},
             {"type": "add_tag", "config": {"tag_name": "Customer"}},
             {"type": "notify", "config": {"target": "owner", "title": "Deal won — create subscription/invoice + onboarding project"}},
             {"type": "create_next_action", "config": {"title": "Start onboarding", "due_in_days": 1}}],
         "reentry_policy": "once", "cooldown_days": 30},
        {"key": "trial_ending", "name": "Trial ending in 3 days",
         "description": "Notify owner and create a follow-up before trial ends.",
         "trigger_type": "trial_ending", "trigger_config": {"days_before": 3},
         "conditions": {"match": "all", "conditions": []},
         "steps": [
             {"type": "notify", "config": {"target": "owner", "title": "Trial ending soon"}},
             {"type": "create_next_action", "config": {"title": "Check in before trial ends", "due_in_days": 0}}],
         "reentry_policy": "cooldown", "cooldown_days": 30},
        {"key": "payment_failed_dunning", "name": "Payment failed → dunning",
         "description": "Notify owner immediately; wait 3 days, then follow-up task.",
         "trigger_type": "payment_failed", "trigger_config": {},
         "conditions": {"match": "all", "conditions": []},
         "steps": [
             {"type": "notify", "config": {"target": "owner", "title": "Payment failed — dunning started"}},
             {"type": "add_tag", "config": {"tag_name": "Payment failed"}},
             {"type": "wait", "config": {"days": 3}},
             {"type": "create_next_action", "config": {"title": "Dunning follow-up (day 3)", "due_in_days": 0}}],
         "reentry_policy": "cooldown", "cooldown_days": 7},
        {"key": "renewal_reminder", "name": "Renewal reminder (7 days)",
         "description": "Notify owner before renewal billing.",
         "trigger_type": "renewal_due", "trigger_config": {"days_before": 7},
         "conditions": {"match": "all", "conditions": []},
         "steps": [{"type": "notify", "config": {"target": "owner", "title": "Renewal coming up"}}],
         "reentry_policy": "cooldown", "cooldown_days": 30},
        {"key": "lead_nurture_form", "name": "New form lead → nurture",
         "description": "Tag new form leads and notify owner. Add a sequence step after choosing your sequence.",
         "trigger_type": "form_submitted", "trigger_config": {},
         "conditions": {"match": "all", "conditions": []},
         "steps": [
             {"type": "add_tag", "config": {"tag_name": "New lead"}},
             {"type": "notify", "config": {"target": "owner", "title": "New form lead"}}],
         "reentry_policy": "cooldown", "cooldown_days": 30},
        {"key": "no_reply_bump", "name": "No reply after 7 days → bump task",
         "description": "Create a bump follow-up task when an email gets no reply.",
         "trigger_type": "no_reply", "trigger_config": {"days": 7},
         "conditions": {"match": "all", "conditions": []},
         "steps": [
             {"type": "create_next_action", "config": {"title": "Bump: no reply after 7 days", "due_in_days": 0}},
             {"type": "notify", "config": {"target": "owner", "title": "No reply — bump task created"}}],
         "reentry_policy": "cooldown", "cooldown_days": 14},
    ]
