"""Phase 9 automations API: CRUD, builder data, templates, enroll, test-run,
run history, scheduled scans, signed webhook trigger."""
import hashlib, hmac, json, secrets, uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import audit
from ..automation_service import (ACTIONS, CONDITION_FIELDS, TRIGGERS,
                                  automation_templates, automation_triggers,
                                  enroll, normalize_triggers,
                                  process_due_automations,
                                  run_scheduled_scans, validate_automation,
                                  validate_automation_detailed)
from ..db import get_db
from ..deps import current_user, require_permission
from ..models import (Automation, AutomationEnrollment, AutomationRun,
                      AutomationStepLog, Contact, ContactBusiness, Deal,
                      Membership, User)
from ..permissions import has_permission

router = APIRouter()


class AutomationIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    status: str = "draft"
    trigger_type: str
    trigger_config: dict = {}
    # Phase B multi-trigger (any-of); stored in trigger_config JSON.
    triggers: list[dict] | None = None
    conditions: dict = {}
    steps: list[dict] = []
    reentry_policy: str = "always"
    cooldown_days: int = Field(default=30, ge=0, le=3650)


class AutomationPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    status: str | None = None
    trigger_type: str | None = None
    trigger_config: dict | None = None
    triggers: list[dict] | None = None
    conditions: dict | None = None
    steps: list[dict] | None = None
    reentry_policy: str | None = None
    cooldown_days: int | None = Field(default=None, ge=0, le=3650)


class ValidateIn(BaseModel):
    trigger_type: str
    trigger_config: dict = {}
    triggers: list[dict] | None = None
    conditions: dict = {}
    steps: list[dict] = []


class EnrollIn(BaseModel):
    contact_business_id: str | None = None
    deal_id: str | None = None
    dry_run: bool = False


def _validate(data, db=None, business_id=None):
    # Drafts/paused: structural validation only, so the canvas can autosave
    # work-in-progress. Publishing (status=active) additionally requires
    # every referenced tag/template/pipeline/stage/sequence to exist in
    # this business (validate_automation_detailed).
    if data.get("status") == "active" and db is not None:
        errors = [e["message"] for e in validate_automation_detailed(
            db, business_id, data["trigger_type"],
            data.get("trigger_config") or {}, data.get("conditions") or {},
            data.get("steps") or [], data.get("triggers"))]
    else:
        errors = validate_automation(data["trigger_type"],
                                     data.get("trigger_config") or {},
                                     data.get("conditions") or {},
                                     data.get("steps") or [],
                                     data.get("triggers"))
    if data.get("status") not in ("draft", "active", "paused"):
        errors.append("status must be draft|active|paused")
    if data.get("reentry_policy") not in ("once", "always", "cooldown"):
        errors.append("reentry_policy must be once|always|cooldown")
    if errors:
        raise HTTPException(422, "; ".join(errors))


def serialize(db, a: Automation, detail=False):
    runs = db.query(AutomationRun).filter_by(automation_id=a.id)
    stored_cfg = json.loads(a.trigger_config or "{}")
    triggers = automation_triggers(a)
    out = {
        "id": a.id, "business_id": a.business_id, "name": a.name,
        "description": a.description, "status": a.status,
        "trigger_type": a.trigger_type,
        "trigger_config": {k: v for k, v in stored_cfg.items()
                           if k != "triggers"},
        "triggers": triggers,
        "conditions": json.loads(a.conditions or "{}"),
        "steps": json.loads(a.steps or "[]"),
        "reentry_policy": a.reentry_policy, "cooldown_days": a.cooldown_days,
        "is_template": a.is_template, "template_key": a.template_key,
        "source": a.source, "has_webhook_secret": bool(a.webhook_secret_hash),
        "webhook_path": f"/api/v1/public/automations/{a.id}/webhook",
        "stats": {
            "runs": runs.count(),
            "completed": runs.filter_by(status="completed").count(),
            "failed": runs.filter_by(status="failed").count(),
            "waiting": runs.filter_by(status="waiting").count(),
            "goal_met": runs.filter_by(status="goal_met").count(),
            "enrollments": db.query(AutomationEnrollment).filter_by(automation_id=a.id).count(),
        },
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "updated_at": a.updated_at.isoformat() if a.updated_at else None,
    }
    return out


def get_automation(db, business_id, automation_id):
    a = db.query(Automation).filter_by(id=automation_id, business_id=business_id).first()
    if not a or a.deleted_at:
        raise HTTPException(404, "Automation not found")
    return a


def serialize_run(db, run, detail=False):
    out = {"id": run.id, "business_id": run.business_id,
           "automation_id": run.automation_id, "enrollment_id": run.enrollment_id,
           "contact_business_id": run.contact_business_id, "deal_id": run.deal_id,
           "trigger_type": run.trigger_type, "event_key": run.event_key,
           "status": run.status, "dry_run": run.dry_run, "error": run.error,
           "started_at": run.started_at.isoformat() if run.started_at else None,
           "finished_at": run.finished_at.isoformat() if run.finished_at else None}
    if detail:
        out["context"] = json.loads(run.context or "{}")
        out["steps"] = [{
            "id": s.id, "step_index": s.step_index, "step_type": s.step_type,
            "status": s.status, "attempts": s.attempts,
            "detail": json.loads(s.detail) if s.detail else None,
            "error": s.error,
            "created_at": s.created_at.isoformat() if s.created_at else None,
        } for s in db.query(AutomationStepLog).filter_by(run_id=run.id)
            .order_by(AutomationStepLog.created_at, AutomationStepLog.step_index).all()]
    return out


@router.get("/api/v1/businesses/{business_id}/automations/meta")
def automation_meta(business_id: str,
                    m: Membership = Depends(require_permission("automations.view"))):
    return {"triggers": sorted(TRIGGERS), "actions": sorted(ACTIONS),
            "condition_fields": sorted(CONDITION_FIELDS),
            "templates": automation_templates()}


@router.post("/api/v1/businesses/{business_id}/automations/validate")
def validate_draft(business_id: str, body: ValidateIn,
                   m: Membership = Depends(require_permission("automations.view")),
                   db: Session = Depends(get_db)):
    """Dry-run publish validation for the visual builder: structural checks
    plus business-scoped reference existence. Errors carry path/step_path
    so the canvas can pin them to nodes. Never writes."""
    errors = validate_automation_detailed(
        db, business_id, body.trigger_type, body.trigger_config,
        body.conditions, body.steps, body.triggers)
    return {"valid": not errors, "errors": errors}


@router.get("/api/v1/businesses/{business_id}/automations")
def list_automations(business_id: str, status: str | None = None,
                     m: Membership = Depends(require_permission("automations.view")),
                     db: Session = Depends(get_db)):
    q = db.query(Automation).filter_by(business_id=business_id).filter(
        Automation.deleted_at.is_(None))
    if status:
        q = q.filter_by(status=status)
    return [serialize(db, a) for a in q.order_by(Automation.created_at.desc()).all()]


@router.post("/api/v1/businesses/{business_id}/automations", status_code=201)
def create_automation(business_id: str, body: AutomationIn,
                      m: Membership = Depends(require_permission("automations.edit")),
                      db: Session = Depends(get_db)):
    data = body.model_dump()
    _validate(data, db, business_id)
    primary_type, stored_cfg, trigger_items = normalize_triggers(
        data["trigger_type"], data["trigger_config"], data.get("triggers"))
    secret = None
    a = Automation(
        business_id=business_id, name=data["name"], description=data["description"],
        status=data["status"], trigger_type=primary_type,
        trigger_config=json.dumps(stored_cfg),
        conditions=json.dumps(data["conditions"]), steps=json.dumps(data["steps"]),
        reentry_policy=data["reentry_policy"], cooldown_days=data["cooldown_days"],
        created_by_user_id=m.user_id)
    if any(t["trigger_type"] == "webhook" for t in trigger_items):
        secret = secrets.token_urlsafe(32)
        a.webhook_secret_hash = hashlib.sha256(secret.encode()).hexdigest()
    db.add(a); db.flush()
    audit(db, business_id=business_id, actor_id=m.user_id, action="automation.create",
          entity_type="automation", entity_id=a.id)
    db.commit(); db.refresh(a)
    out = serialize(db, a, detail=True)
    if secret:
        out["webhook_secret"] = secret  # shown once
    return out


@router.get("/api/v1/businesses/{business_id}/automations/{automation_id}")
def get_one(business_id: str, automation_id: str,
            m: Membership = Depends(require_permission("automations.view")),
            db: Session = Depends(get_db)):
    return serialize(db, get_automation(db, business_id, automation_id), detail=True)


@router.patch("/api/v1/businesses/{business_id}/automations/{automation_id}")
def patch_automation(business_id: str, automation_id: str, body: AutomationPatch,
                     m: Membership = Depends(require_permission("automations.edit")),
                     db: Session = Depends(get_db)):
    a = get_automation(db, business_id, automation_id)
    data = body.model_dump(exclude_unset=True)
    stored_cfg = json.loads(a.trigger_config or "{}")
    merged = {"trigger_type": data.get("trigger_type", a.trigger_type),
              "trigger_config": data.get(
                  "trigger_config",
                  {k: v for k, v in stored_cfg.items() if k != "triggers"}),
              # Explicit triggers win; otherwise keep stored multi-trigger
              # unless the caller replaced the single trigger outright.
              "triggers": data.get("triggers", None if (
                  "trigger_type" in data or "trigger_config" in data)
                  else stored_cfg.get("triggers")),
              "conditions": data.get("conditions", json.loads(a.conditions or "{}")),
              "steps": data.get("steps", json.loads(a.steps or "[]")),
              "status": data.get("status", a.status),
              "reentry_policy": data.get("reentry_policy", a.reentry_policy)}
    _validate(merged, db, business_id)
    primary_type, new_cfg, trigger_items = normalize_triggers(
        merged["trigger_type"], merged["trigger_config"], merged["triggers"])
    secret = None
    for key, value in data.items():
        if key in ("trigger_type", "trigger_config", "triggers"):
            continue  # applied normalized below
        if key in ("conditions", "steps"):
            setattr(a, key, json.dumps(value))
        else:
            setattr(a, key, value)
    a.trigger_type = primary_type
    a.trigger_config = json.dumps(new_cfg)
    if any(t["trigger_type"] == "webhook" for t in trigger_items) \
            and not a.webhook_secret_hash:
        secret = secrets.token_urlsafe(32)
        a.webhook_secret_hash = hashlib.sha256(secret.encode()).hexdigest()
    audit(db, business_id=business_id, actor_id=m.user_id, action="automation.update",
          entity_type="automation", entity_id=a.id, details={"fields": sorted(data)})
    db.commit(); db.refresh(a)
    out = serialize(db, a, detail=True)
    if secret:
        out["webhook_secret"] = secret
    return out


@router.delete("/api/v1/businesses/{business_id}/automations/{automation_id}")
def delete_automation(business_id: str, automation_id: str,
                      m: Membership = Depends(require_permission("automations.edit")),
                      db: Session = Depends(get_db)):
    from ..models import now as _now
    a = get_automation(db, business_id, automation_id)
    a.deleted_at = _now(); a.status = "paused"
    audit(db, business_id=business_id, actor_id=m.user_id, action="automation.delete",
          entity_type="automation", entity_id=a.id)
    db.commit()
    return {"ok": True}


@router.post("/api/v1/businesses/{business_id}/automations/templates/{template_key}/clone",
             status_code=201)
def clone_template(business_id: str, template_key: str,
                   m: Membership = Depends(require_permission("automations.edit")),
                   db: Session = Depends(get_db)):
    template = next((t for t in automation_templates() if t["key"] == template_key), None)
    if not template:
        raise HTTPException(404, "Template not found")
    a = Automation(
        business_id=business_id, name=template["name"],
        description=template["description"], status="draft",
        trigger_type=template["trigger_type"],
        trigger_config=json.dumps(template["trigger_config"]),
        conditions=json.dumps(template["conditions"]),
        steps=json.dumps(template["steps"]),
        reentry_policy=template["reentry_policy"],
        cooldown_days=template["cooldown_days"],
        is_template=False, template_key=template_key, source="template",
        created_by_user_id=m.user_id)
    db.add(a); db.flush()
    audit(db, business_id=business_id, actor_id=m.user_id, action="automation.clone_template",
          entity_type="automation", entity_id=a.id, details={"template": template_key})
    db.commit(); db.refresh(a)
    return serialize(db, a, detail=True)


@router.post("/api/v1/businesses/{business_id}/automations/{automation_id}/clone",
             status_code=201)
def clone_automation(business_id: str, automation_id: str,
                     m: Membership = Depends(require_permission("automations.edit")),
                     db: Session = Depends(get_db)):
    src = get_automation(db, business_id, automation_id)
    a = Automation(business_id=business_id, name=f"{src.name} (copy)",
                   description=src.description, status="draft",
                   trigger_type=src.trigger_type, trigger_config=src.trigger_config,
                   conditions=src.conditions, steps=src.steps,
                   reentry_policy=src.reentry_policy, cooldown_days=src.cooldown_days,
                   template_key=src.template_key, source="clone",
                   created_by_user_id=m.user_id)
    db.add(a); db.commit(); db.refresh(a)
    return serialize(db, a, detail=True)


@router.post("/api/v1/businesses/{business_id}/automations/{automation_id}/webhook-secret")
def regenerate_secret(business_id: str, automation_id: str,
                      m: Membership = Depends(require_permission("automations.edit")),
                      db: Session = Depends(get_db)):
    a = get_automation(db, business_id, automation_id)
    secret = secrets.token_urlsafe(32)
    a.webhook_secret_hash = hashlib.sha256(secret.encode()).hexdigest()
    audit(db, business_id=business_id, actor_id=m.user_id,
          action="automation.webhook_secret_regenerated",
          entity_type="automation", entity_id=a.id)
    db.commit()
    return {"webhook_secret": secret,
            "webhook_path": f"/api/v1/public/automations/{a.id}/webhook"}


def _context(db, business_id, body: EnrollIn):
    context = {}
    if body.contact_business_id:
        cb = db.query(ContactBusiness).filter_by(
            id=body.contact_business_id, business_id=business_id).first()
        if not cb or cb.deleted_at:
            raise HTTPException(404, "Contact not found")
        context["contact_business_id"] = cb.id
    if body.deal_id:
        deal = db.query(Deal).filter_by(id=body.deal_id, business_id=business_id).first()
        if not deal or deal.deleted_at:
            raise HTTPException(404, "Deal not found")
        context["deal_id"] = deal.id
        context.setdefault("contact_business_id", deal.contact_business_id)
    return context


@router.post("/api/v1/businesses/{business_id}/automations/{automation_id}/enroll",
             status_code=201)
def enroll_contact(business_id: str, automation_id: str, body: EnrollIn,
                   m: Membership = Depends(require_permission("automations.edit")),
                   db: Session = Depends(get_db)):
    a = get_automation(db, business_id, automation_id)
    context = _context(db, business_id, body)
    run = enroll(db, a, context, event_key=f"manual:{uuid.uuid4()}",
                 actor_id=m.user_id, dry_run=body.dry_run, force=True)
    audit(db, business_id=business_id, actor_id=m.user_id,
          action="automation.test_run" if body.dry_run else "automation.enroll",
          entity_type="automation", entity_id=a.id, details={"run_id": run.id})
    db.commit(); db.refresh(run)
    return serialize_run(db, run, detail=True)


@router.post("/api/v1/businesses/{business_id}/automations/{automation_id}/test-run",
             status_code=201)
def test_run(business_id: str, automation_id: str, body: EnrollIn,
             m: Membership = Depends(require_permission("automations.edit")),
             db: Session = Depends(get_db)):
    body.dry_run = True
    return enroll_contact(business_id, automation_id, body, m, db)


@router.get("/api/v1/businesses/{business_id}/automations/{automation_id}/runs")
def list_runs(business_id: str, automation_id: str, limit: int = 100,
              m: Membership = Depends(require_permission("automations.view")),
              db: Session = Depends(get_db)):
    a = get_automation(db, business_id, automation_id)
    rows = (db.query(AutomationRun).filter_by(automation_id=a.id)
            .order_by(AutomationRun.started_at.desc())
            .limit(max(1, min(limit, 500))).all())
    return [serialize_run(db, r, detail=True) for r in rows]


@router.get("/api/v1/businesses/{business_id}/automation-runs")
def all_runs(business_id: str, limit: int = 100,
             m: Membership = Depends(require_permission("automations.view")),
             db: Session = Depends(get_db)):
    rows = (db.query(AutomationRun).filter_by(business_id=business_id)
            .order_by(AutomationRun.started_at.desc())
            .limit(max(1, min(limit, 500))).all())
    names = {a.id: a.name for a in db.query(Automation).filter_by(business_id=business_id).all()}
    out = []
    for r in rows:
        item = serialize_run(db, r, detail=True)
        item["automation_name"] = names.get(r.automation_id)
        out.append(item)
    return out


@router.post("/api/v1/businesses/{business_id}/automations/process-due")
def process_due(business_id: str,
                m: Membership = Depends(require_permission("automations.edit")),
                db: Session = Depends(get_db)):
    # Worker processes all businesses; this endpoint is business-scoped by
    # filtering results (due processing itself is idempotent + isolated).
    results = [r for r in process_due_automations(db)
               if db.get(AutomationEnrollment, r["enrollment_id"]) is not None
               and db.get(AutomationEnrollment, r["enrollment_id"]).business_id == business_id]
    db.commit()
    return {"processed": results}


@router.post("/api/v1/businesses/{business_id}/automations/run-scans")
def run_scans(business_id: str,
              m: Membership = Depends(require_permission("automations.edit")),
              db: Session = Depends(get_db)):
    results = [r for r in run_scheduled_scans(db)
               if (db.get(Automation, r["automation_id"]) or Automation()).business_id == business_id]
    db.commit()
    return {"runs": results}


@router.post("/api/v1/public/automations/{automation_id}/webhook", status_code=201)
async def automation_webhook(automation_id: str, request: Request,
                             db: Session = Depends(get_db)):
    a = db.get(Automation, automation_id)
    if not a or a.deleted_at or a.status != "active" or not any(
            t["trigger_type"] == "webhook" for t in automation_triggers(a)):
        raise HTTPException(404, "Automation not found")
    provided = request.headers.get("x-automation-secret", "")
    expected = a.webhook_secret_hash or ""
    if not expected or not hmac.compare_digest(
            hashlib.sha256(provided.encode()).hexdigest(), expected):
        raise HTTPException(401, "Invalid webhook secret")
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        raise HTTPException(422, "JSON object required")
    context = {"payload": {k: v for k, v in list(payload.items())[:50]
                           if isinstance(v, (str, int, float, bool, type(None)))}}
    cb = None
    if payload.get("contact_business_id"):
        cb = db.query(ContactBusiness).filter_by(
            id=str(payload["contact_business_id"]), business_id=a.business_id).first()
    elif payload.get("email"):
        cb = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
              .filter(ContactBusiness.business_id == a.business_id,
                      Contact.email == str(payload["email"]).lower()).first())
    if cb and not cb.deleted_at:
        context["contact_business_id"] = cb.id
    if payload.get("deal_id"):
        deal = db.query(Deal).filter_by(id=str(payload["deal_id"]),
                                        business_id=a.business_id).first()
        if deal and not deal.deleted_at:
            context["deal_id"] = deal.id
            context.setdefault("contact_business_id", deal.contact_business_id)
    event_key = request.headers.get("idempotency-key") or str(payload.get("event_id") or uuid.uuid4())
    from ..automation_service import evaluate_conditions
    if not evaluate_conditions(db, a.business_id, context, json.loads(a.conditions or "{}")):
        return {"ok": True, "skipped": "conditions"}
    run = enroll(db, a, context, event_key=f"webhook:{event_key}")
    db.commit()
    return {"ok": True, "run_id": run.id, "status": run.status}
