"""Phase 11 AI endpoints. Key never leaves backend; not_configured is a
graceful 503 with setup instructions, never fake AI output."""
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import ai_service
from ..audit import audit
from ..db import get_db
from ..deps import require_permission
from ..models import (AiCache, AiUsageLog, ContactBusiness, Conversation,
                      Deal, Membership, Pipeline)
from ..permissions import has_permission
from .analytics import (dashboard_data, forecast_data, funnel_data,
                        lost_reasons_data, parse_range)
from .finance import finance_summary

router = APIRouter(tags=["ai"])


def _run(db, fn):
    try:
        out = fn()
    except ai_service.AiError as exc:
        db.commit()  # persist usage log for failed/blocked attempts
        raise HTTPException(exc.status, str(exc))
    db.commit()
    return out


class SettingsPatch(BaseModel):
    enabled: bool | None = None
    monthly_budget_microusd: int | None = Field(default=None, ge=0)
    auto_classify: bool | None = None
    suggested_replies: bool | None = None
    model_overrides: dict[str, str] | None = None


class ToneBody(BaseModel):
    tone: str = "friendly"


class PersonalizeBody(BaseModel):
    contact_business_id: str
    template_text: str = ""
    goal: str = "cold outreach"


class CopilotBody(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


def _settings_out(db, business_id):
    row = ai_service.get_ai_settings(db, business_id)
    return {
        "business_id": business_id,
        "configured": ai_service.is_configured(),
        "key_present": ai_service.is_configured(),  # boolean only, never key
        "enabled": row.enabled,
        "monthly_budget_microusd": row.monthly_budget_microusd,
        "month_usage_microusd": ai_service.month_usage_microusd(db, business_id),
        "auto_classify": row.auto_classify,
        "suggested_replies": row.suggested_replies,
        "models": {task: ai_service.model_for(db, business_id, task)
                   for task in ai_service.TASKS},
        "model_overrides": json.loads(row.model_overrides or "{}"),
        "setup_hint": None if ai_service.is_configured() else
        "Set OPENROUTER_API_KEY in backend .env and restart the backend.",
    }


@router.get("/api/v1/businesses/{business_id}/ai/settings")
def get_settings(business_id: str,
                 m: Membership = Depends(require_permission("ai.view")),
                 db: Session = Depends(get_db)):
    out = _settings_out(db, business_id)
    db.commit()
    return out


@router.patch("/api/v1/businesses/{business_id}/ai/settings")
def patch_settings(business_id: str, body: SettingsPatch,
                   m: Membership = Depends(require_permission("ai.manage")),
                   db: Session = Depends(get_db)):
    row = ai_service.get_ai_settings(db, business_id)
    for field in ("enabled", "monthly_budget_microusd", "auto_classify",
                  "suggested_replies"):
        value = getattr(body, field)
        if value is not None:
            setattr(row, field, value)
    if body.model_overrides is not None:
        cleaned = {k: v.strip() for k, v in body.model_overrides.items()
                   if k in ai_service.TASKS and isinstance(v, str) and v.strip()}
        row.model_overrides = json.dumps(cleaned)
    audit(db, business_id=business_id, actor_id=m.user_id,
          action="ai.settings_update", entity_type="ai_settings",
          entity_id=row.id)
    db.commit()
    return _settings_out(db, business_id)


@router.get("/api/v1/businesses/{business_id}/ai/usage")
def usage(business_id: str, limit: int = 50,
          m: Membership = Depends(require_permission("ai.view")),
          db: Session = Depends(get_db)):
    rows = (db.query(AiUsageLog).filter_by(business_id=business_id)
            .order_by(AiUsageLog.created_at.desc())
            .limit(max(1, min(limit, 200))).all())
    return {"month_usage_microusd":
            ai_service.month_usage_microusd(db, business_id),
            "logs": [{"id": r.id, "task": r.task, "model": r.model,
                      "prompt_tokens": r.prompt_tokens,
                      "completion_tokens": r.completion_tokens,
                      "total_tokens": r.total_tokens,
                      "cost_microusd": r.cost_microusd, "status": r.status,
                      "latency_ms": r.latency_ms,
                      "created_at": r.created_at.isoformat()
                      if r.created_at else None} for r in rows]}


def _conversation(db, business_id, conversation_id):
    conv = db.query(Conversation).filter_by(
        id=conversation_id, business_id=business_id).filter(
        Conversation.deleted_at.is_(None)).first()
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return conv


@router.post("/api/v1/businesses/{business_id}/ai/conversations/{conversation_id}/classify")
def classify(business_id: str, conversation_id: str,
             m: Membership = Depends(require_permission("ai.use")),
             db: Session = Depends(get_db)):
    conv = _conversation(db, business_id, conversation_id)
    return _run(db, lambda: ai_service.classify_conversation(db, conv, m.user_id))


@router.post("/api/v1/businesses/{business_id}/ai/conversations/{conversation_id}/suggested-reply")
def suggested_reply(business_id: str, conversation_id: str, body: ToneBody,
                    m: Membership = Depends(require_permission("ai.use")),
                    db: Session = Depends(get_db)):
    conv = _conversation(db, business_id, conversation_id)
    tone = body.tone if body.tone in {
        "friendly", "professional", "short", "warm", "direct"} else "friendly"
    return _run(db, lambda: ai_service.suggested_reply(db, conv, m.user_id, tone))


@router.post("/api/v1/businesses/{business_id}/ai/personalize")
def personalize(business_id: str, body: PersonalizeBody,
                m: Membership = Depends(require_permission("ai.use")),
                db: Session = Depends(get_db)):
    cb = db.query(ContactBusiness).filter_by(
        id=body.contact_business_id, business_id=business_id).filter(
        ContactBusiness.deleted_at.is_(None)).first()
    if not cb:
        raise HTTPException(404, "Contact not found in this business")
    return _run(db, lambda: ai_service.personalize(
        db, business_id, m.user_id, cb, body.template_text, body.goal))


@router.post("/api/v1/businesses/{business_id}/ai/rejection-summary")
def rejection_summary(business_id: str, period: str = "90d",
                      pipeline_id: str | None = None, force: bool = False,
                      m: Membership = Depends(require_permission("ai.use")),
                      db: Session = Depends(get_db)):
    if not has_permission(m.role, "deals.view"):
        raise HTTPException(403, "Missing permission: deals.view")
    start, end, _, _, label = parse_range(period)
    data = lost_reasons_data(db, [business_id], start, end, pipeline_id)
    if not data["total_exits"]:
        return {"headline": "No lost deals in this period yet.",
                "themes": [], "recommendations": [], "total_exits": 0,
                "period": label, "cached": False, "empty": True}
    return _run(db, lambda: ai_service.rejection_summary(
        db, business_id, m.user_id, data["ai_payload"], label, force))


@router.get("/api/v1/businesses/{business_id}/ai/rejection-summary/cached")
def rejection_cached(business_id: str, period: str = "90d",
                     m: Membership = Depends(require_permission("ai.view")),
                     db: Session = Depends(get_db)):
    row = (db.query(AiCache).filter_by(business_id=business_id,
                                       kind="rejection_summary")
           .order_by(AiCache.updated_at.desc()).first())
    if not row:
        return {"cached": False, "empty": True,
                "configured": ai_service.is_configured()}
    data = json.loads(row.payload)
    data["cached"] = True
    return data


@router.post("/api/v1/businesses/{business_id}/ai/contacts/{contact_business_id}/summary")
def contact_summary(business_id: str, contact_business_id: str,
                    m: Membership = Depends(require_permission("ai.use")),
                    db: Session = Depends(get_db)):
    cb = db.query(ContactBusiness).filter_by(
        id=contact_business_id, business_id=business_id).filter(
        ContactBusiness.deleted_at.is_(None)).first()
    if not cb:
        raise HTTPException(404, "Contact not found in this business")
    return _run(db, lambda: ai_service.contact_summary(
        db, business_id, m.user_id, cb))


@router.get("/api/v1/businesses/{business_id}/ai/contacts/{contact_business_id}/summary/cached")
def contact_summary_cached(business_id: str, contact_business_id: str,
                           m: Membership = Depends(require_permission("ai.view")),
                           db: Session = Depends(get_db)):
    row = db.query(AiCache).filter_by(
        business_id=business_id,
        cache_key=f"contact_summary:{contact_business_id}").first()
    if not row:
        return {"empty": True, "configured": ai_service.is_configured()}
    return json.loads(row.payload)


def _dashboard(db, business_id, m):
    start, end, prev_start, prev_end, _ = parse_range("30d")
    finance_ids = [business_id] if has_permission(m.role, "finance.view") else []
    return dashboard_data(db, [business_id], finance_ids, start, end,
                          prev_start, prev_end, project_ids=[business_id],
                          user_id=m.user_id)


@router.post("/api/v1/businesses/{business_id}/ai/daily-briefing")
def daily_briefing(business_id: str,
                   m: Membership = Depends(require_permission("ai.use")),
                   db: Session = Depends(get_db)):
    dash = _dashboard(db, business_id, m)
    return _run(db, lambda: ai_service.daily_briefing(
        db, business_id, m.user_id, dash))


@router.get("/api/v1/businesses/{business_id}/ai/daily-briefing/cached")
def briefing_cached(business_id: str,
                    m: Membership = Depends(require_permission("ai.view")),
                    db: Session = Depends(get_db)):
    row = (db.query(AiCache).filter_by(business_id=business_id,
                                       kind="daily_briefing")
           .order_by(AiCache.updated_at.desc()).first())
    if not row:
        return {"empty": True, "configured": ai_service.is_configured()}
    return json.loads(row.payload)


@router.post("/api/v1/businesses/{business_id}/ai/copilot")
def copilot(business_id: str, body: CopilotBody,
            m: Membership = Depends(require_permission("ai.use")),
            db: Session = Depends(get_db)):
    """Safe predefined data tools only; finance included only with finance.view."""
    start, end, _, _, _ = parse_range("90d")
    data = {"finance_access": has_permission(m.role, "finance.view"),
            "dashboard": _dashboard(db, business_id, m),
            "forecast": forecast_data(db, [business_id]),
            "lost_reasons": lost_reasons_data(db, [business_id], start, end)}
    pipe = (db.query(Pipeline).filter_by(business_id=business_id)
            .filter(Pipeline.deleted_at.is_(None))
            .order_by(Pipeline.is_default.desc()).first())
    if pipe and has_permission(m.role, "deals.view"):
        data["funnel"] = funnel_data(db, business_id, pipe.id, start, end)
    if has_permission(m.role, "finance.view"):
        data["finance"] = finance_summary(db, [business_id])
    else:
        data["finance"] = {"status": "permission_denied",
                           "note": "User has no finance.view; refuse finance numbers."}
    # Trim bulky series.
    data["dashboard"].pop("revenue_series", None)
    out = _run(db, lambda: ai_service.copilot(
        db, business_id, m.user_id, body.question, data))
    audit(db, business_id=business_id, actor_id=m.user_id,
          action="ai.copilot", entity_type="ai", details={"chars": len(body.question)})
    db.commit()
    return out
