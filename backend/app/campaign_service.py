"""Professional campaigns: audience builder resolution, paced-send plan
computation, recipient snapshot/queue and progress.

Pace rules (single source of truth, mirrored by frontend lib/campaignPace.ts):
- immediate: everyone at launch time. scheduled: everyone at scheduled_at.
- paced: pace_per_day on the first sending day; each later sending day the
  cap is round(base * (1 + ramp_percent/100) ** day_index) + ramp_amount *
  day_index, clamped to pace_cap when set. Weekdays-only skips Sat/Sun in
  the plan timezone. Spread N hours distributes that day's batch evenly
  over N hours from the start time (0 = burst at the start time).
- The sending account's daily/warmup cap is a second ceiling: the lower
  wins, both in the estimate/snapshot schedule and again in the worker
  (which defers overflow to the next eligible day, never exceeds).
All stored datetimes are timezone-aware UTC; plan date/time are wall-clock
in pace_timezone (DST-safe via zoneinfo per-date construction).
"""
import hashlib, json, re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func
from sqlalchemy.orm import Session

from .models import (CampaignRecipient, Contact, ContactBusiness, ContactList,
                     ContactListMember, ContactTag, CustomField,
                     CustomFieldValue, EmailCampaign, EmailJob, EmailSend,
                     Segment, Suppression, Tag, now)

LIFECYCLES = {"lead", "mql", "sql", "opportunity", "customer", "churned", "partner"}
BAD_STATUSES = {"unsubscribed", "bounced", "complained", "suppressed"}
FILTER_FIELDS = {"lifecycle_stage", "email_status", "lead_score", "source",
                 "country", "city", "language", "owner_user_id", "company_id",
                 "tag_id", "list_id"}
FILTER_OPS = {"eq", "neq", "contains", "gte", "lte", "in"}
SEND_MODES = {"immediate", "scheduled", "paced"}
MAX_AUDIENCE_IDS = 200


def _tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "Europe/Budapest")
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Unknown timezone: {name}")


def _aware(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


# ---------------- pace plan ----------------
def normalize_plan(raw: dict | None, business_timezone: str | None = None) -> dict:
    raw = raw or {}
    mode = raw.get("send_mode") or "immediate"
    if mode not in SEND_MODES:
        raise ValueError("send_mode must be immediate, scheduled or paced")
    tz_name = raw.get("pace_timezone") or business_timezone or "Europe/Budapest"
    _tz(tz_name)
    pace_time = raw.get("pace_time") or "09:00"
    if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(pace_time)):
        raise ValueError("pace_time must be HH:MM")
    start_date = raw.get("pace_start_date") or None
    if start_date:
        try:
            date.fromisoformat(str(start_date))
        except ValueError:
            raise ValueError("pace_start_date must be YYYY-MM-DD")
    per_day = raw.get("pace_per_day")
    if mode == "paced":
        if not per_day or int(per_day) < 1:
            raise ValueError("Paced sending needs pace_per_day of at least 1")
    scheduled_at = raw.get("scheduled_at")
    if isinstance(scheduled_at, str) and scheduled_at:
        scheduled_at = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))
    if mode == "scheduled" and not scheduled_at:
        raise ValueError("Scheduled sending needs scheduled_at")
    spread = float(raw.get("pace_spread_hours") or 0)
    if spread < 0 or spread > 24:
        raise ValueError("pace_spread_hours must be between 0 and 24")
    plan = {
        "send_mode": mode,
        "scheduled_at": _aware(scheduled_at) if isinstance(scheduled_at, datetime) else None,
        "pace_per_day": int(per_day) if per_day else None,
        "pace_start_date": str(start_date) if start_date else None,
        "pace_time": str(pace_time),
        "pace_timezone": tz_name,
        "pace_weekdays_only": bool(raw.get("pace_weekdays_only")),
        "pace_spread_hours": spread,
        "pace_ramp_amount": max(0, int(raw.get("pace_ramp_amount") or 0)),
        "pace_ramp_percent": max(0, int(raw.get("pace_ramp_percent") or 0)),
        "pace_cap": int(raw["pace_cap"]) if raw.get("pace_cap") else None,
    }
    if plan["pace_cap"] is not None and plan["pace_cap"] < 1:
        raise ValueError("pace_cap must be at least 1")
    if plan["pace_ramp_percent"] > 1000:
        raise ValueError("pace_ramp_percent is too large")
    return plan


def plan_from_campaign(c: EmailCampaign) -> dict:
    return normalize_plan({
        "send_mode": c.send_mode or ("scheduled" if c.scheduled_at else "immediate"),
        "scheduled_at": c.scheduled_at, "pace_per_day": c.pace_per_day,
        "pace_start_date": c.pace_start_date, "pace_time": c.pace_time,
        "pace_timezone": c.pace_timezone,
        "pace_weekdays_only": c.pace_weekdays_only,
        "pace_spread_hours": c.pace_spread_hours,
        "pace_ramp_amount": c.pace_ramp_amount,
        "pace_ramp_percent": c.pace_ramp_percent, "pace_cap": c.pace_cap})


def apply_plan(c: EmailCampaign, plan: dict) -> None:
    c.send_mode = plan["send_mode"]
    c.scheduled_at = plan["scheduled_at"]
    c.pace_per_day = plan["pace_per_day"]
    c.pace_start_date = plan["pace_start_date"]
    c.pace_time = plan["pace_time"]
    c.pace_timezone = plan["pace_timezone"]
    c.pace_weekdays_only = plan["pace_weekdays_only"]
    c.pace_spread_hours = plan["pace_spread_hours"]
    c.pace_ramp_amount = plan["pace_ramp_amount"]
    c.pace_ramp_percent = plan["pace_ramp_percent"]
    c.pace_cap = plan["pace_cap"]


def cap_for_day_index(plan: dict, day_index: int) -> int:
    base = plan["pace_per_day"] or 0
    cap = round(base * (1 + plan["pace_ramp_percent"] / 100) ** day_index) \
        + plan["pace_ramp_amount"] * day_index
    if plan["pace_cap"]:
        cap = min(cap, plan["pace_cap"])
    return max(0, cap)


def _local_start(plan: dict, d: date) -> datetime:
    hh, mm = (int(x) for x in plan["pace_time"].split(":"))
    return datetime.combine(d, time(hh, mm), tzinfo=_tz(plan["pace_timezone"]))


def _eligible(plan: dict, d: date) -> bool:
    return not plan["pace_weekdays_only"] or d.weekday() < 5


def compute_batches(count: int, plan: dict, *, at: datetime | None = None,
                    account_cap_for_date=None,
                    first_day_capacity: int | None = None) -> list[dict]:
    """[{date, count, cap, effective_cap, first_at, last_at, times[]}] UTC."""
    at = _aware(at) or now()
    if count <= 0:
        return []
    if plan["send_mode"] == "immediate":
        return [{"date": at.astimezone(_tz(plan["pace_timezone"])).date().isoformat(),
                 "count": count, "cap": None, "effective_cap": None,
                 "first_at": at, "last_at": at, "times": [at] * count}]
    if plan["send_mode"] == "scheduled":
        when = plan["scheduled_at"] or at
        return [{"date": when.astimezone(_tz(plan["pace_timezone"])).date().isoformat(),
                 "count": count, "cap": None, "effective_cap": None,
                 "first_at": when, "last_at": when, "times": [when] * count}]
    tz = _tz(plan["pace_timezone"])
    today_local = at.astimezone(tz).date()
    start = date.fromisoformat(plan["pace_start_date"]) if plan["pace_start_date"] \
        else today_local
    # A start date in the past begins today; a future date is honored even
    # if its start time today has passed.
    d = max(start, today_local) if start <= today_local else start
    batches, remaining, day_index = [], count, 0
    # Ramp day index counts eligible days from the planned start date, so a
    # delayed launch keeps the ramp position it would have had.
    probe = start
    while probe < d:
        if _eligible(plan, probe):
            day_index += 1
        probe += timedelta(days=1)
    guard = 0
    while remaining > 0:
        guard += 1
        if guard > 3650:
            raise ValueError("Pace plan would take over 10 years — raise the daily amount")
        if not _eligible(plan, d):
            d += timedelta(days=1)
            continue
        cap = cap_for_day_index(plan, day_index)
        effective = cap
        if account_cap_for_date is not None:
            account_cap = account_cap_for_date(d, day_index)
            if account_cap is not None:
                effective = min(effective, max(0, int(account_cap)))
        if not batches and first_day_capacity is not None:
            effective = min(effective, max(0, first_day_capacity))
        if effective <= 0:
            # Account cap exhausted/zero that day: defer whole batch onward.
            batches.append({"date": d.isoformat(), "count": 0, "cap": cap,
                            "effective_cap": 0, "first_at": None,
                            "last_at": None, "times": []})
            d += timedelta(days=1)
            day_index += 1
            continue
        take = min(remaining, effective)
        day_start = _local_start(plan, d)
        if not batches and day_start.astimezone(timezone.utc) < at:
            day_start = at.astimezone(tz)  # start now, spread from now
        spread_seconds = plan["pace_spread_hours"] * 3600
        times = []
        for j in range(take):
            offset = spread_seconds * j / take if spread_seconds else 0
            # Add in UTC so DST transitions shift wall time correctly.
            times.append((day_start.astimezone(timezone.utc)
                          + timedelta(seconds=offset)))
        batches.append({"date": d.isoformat(), "count": take, "cap": cap,
                        "effective_cap": effective, "first_at": times[0],
                        "last_at": times[-1], "times": times})
        remaining -= take
        d += timedelta(days=1)
        day_index += 1
    return batches


def compute_schedule(count: int, plan: dict, **kw) -> list[datetime]:
    times: list[datetime] = []
    for batch in compute_batches(count, plan, **kw):
        times.extend(batch["times"])
    return times


def schedule_summary(count: int, plan: dict, **kw) -> dict:
    batches = compute_batches(count, plan, **kw)
    sending = [b for b in batches if b["count"]]
    return {
        "total": count,
        "send_mode": plan["send_mode"],
        "per_day": plan["pace_per_day"],
        "sending_days": len(sending),
        "calendar_days": (date.fromisoformat(sending[-1]["date"])
                          - date.fromisoformat(sending[0]["date"])).days + 1
                         if sending else 0,
        "start_at": sending[0]["first_at"].isoformat() if sending else None,
        "finish_at": sending[-1]["last_at"].isoformat() if sending else None,
        "finish_date": sending[-1]["date"] if sending else None,
        "timezone": plan["pace_timezone"],
        "batches": [{"date": b["date"], "count": b["count"], "cap": b["cap"],
                     "effective_cap": b["effective_cap"],
                     "first_at": b["first_at"].isoformat() if b["first_at"] else None,
                     "last_at": b["last_at"].isoformat() if b["last_at"] else None}
                    for b in batches[:120]],
        "batches_truncated": len(batches) > 120,
    }


def pace_cap_today(plan: dict, at: datetime) -> int | None:
    """Campaign pace ceiling for the local day containing `at`
    (None = no pace ceiling for immediate/scheduled)."""
    if plan["send_mode"] != "paced":
        return None
    tz = _tz(plan["pace_timezone"])
    today = at.astimezone(tz).date()
    if not _eligible(plan, today):
        return 0
    start = date.fromisoformat(plan["pace_start_date"]) if plan["pace_start_date"] else today
    if today < start:
        return 0
    idx, probe = 0, start
    while probe < today:
        if _eligible(plan, probe):
            idx += 1
        probe += timedelta(days=1)
    return cap_for_day_index(plan, idx)


def next_eligible_start(plan: dict, after: datetime) -> datetime:
    """Start instant (UTC) of the next eligible sending day after `after`."""
    tz = _tz(plan["pace_timezone"])
    d = after.astimezone(tz).date() + timedelta(days=1)
    while not _eligible(plan, d):
        d += timedelta(days=1)
    return _local_start(plan, d).astimezone(timezone.utc)


def local_day_bounds(tz_name: str, at: datetime) -> tuple[datetime, datetime]:
    tz = _tz(tz_name)
    d = at.astimezone(tz).date()
    start = datetime.combine(d, time.min, tzinfo=tz)
    end = datetime.combine(d + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


# ---------------- audience builder ----------------
def _id_list(raw, key) -> list[str]:
    value = (raw or {}).get(key) or []
    if not isinstance(value, list) or len(value) > MAX_AUDIENCE_IDS:
        raise ValueError(f"{key} must be a list of at most {MAX_AUDIENCE_IDS} ids")
    return [str(v) for v in value if v]


def normalize_audience(raw: dict | None, *, legacy_type: str = "all_subscribed",
                       legacy_id: str | None = None,
                       exclude_tag_ids=None, exclude_list_ids=None) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    if not raw:
        include = {"all_subscribed": legacy_type == "all_subscribed",
                   "list_ids": [legacy_id] if legacy_type == "list" and legacy_id else [],
                   "tag_ids": [legacy_id] if legacy_type == "tag" and legacy_id else [],
                   "segment_ids": [legacy_id] if legacy_type == "segment" and legacy_id else [],
                   "lifecycle_stages": [], "custom_filter": {"match": "all", "conditions": []}}
        return {"include": include,
                "exclude": {"tag_ids": list(exclude_tag_ids or []),
                            "list_ids": list(exclude_list_ids or []),
                            "segment_ids": [], "lifecycle_stages": [],
                            "already_sent_campaign_ids": []}}
    inc, exc = raw.get("include") or {}, raw.get("exclude") or {}
    conditions = ((inc.get("custom_filter") or {}).get("conditions") or [])
    if len(conditions) > 20:
        raise ValueError("At most 20 custom filter conditions")
    clean_conditions = []
    for cond in conditions:
        field, op = str(cond.get("field") or ""), str(cond.get("op") or "eq")
        if op not in FILTER_OPS:
            raise ValueError(f"Unsupported filter operator: {op}")
        if field not in FILTER_FIELDS and not field.startswith("custom:"):
            raise ValueError(f"Unsupported filter field: {field}")
        clean_conditions.append({"field": field, "op": op, "value": cond.get("value")})
    for stages in (inc.get("lifecycle_stages") or [], exc.get("lifecycle_stages") or []):
        bad = set(stages) - LIFECYCLES
        if bad:
            raise ValueError(f"Unknown lifecycle stage: {sorted(bad)[0]}")
    return {
        "include": {
            "all_subscribed": bool(inc.get("all_subscribed")),
            "list_ids": _id_list(inc, "list_ids"), "tag_ids": _id_list(inc, "tag_ids"),
            "segment_ids": _id_list(inc, "segment_ids"),
            "lifecycle_stages": list(inc.get("lifecycle_stages") or []),
            "custom_filter": {"match": "any" if (inc.get("custom_filter") or {}).get("match") == "any" else "all",
                              "conditions": clean_conditions}},
        "exclude": {
            "tag_ids": _id_list(exc, "tag_ids"), "list_ids": _id_list(exc, "list_ids"),
            "segment_ids": _id_list(exc, "segment_ids"),
            "lifecycle_stages": list(exc.get("lifecycle_stages") or []),
            "already_sent_campaign_ids": _id_list(exc, "already_sent_campaign_ids")},
    }


def audience_from_campaign(c: EmailCampaign) -> dict:
    try:
        raw = json.loads(c.audience_json or "{}")
    except ValueError:
        raw = {}
    return normalize_audience(
        raw, legacy_type=c.audience_type or "all_subscribed",
        legacy_id=c.audience_id,
        exclude_tag_ids=json.loads(c.exclude_tag_ids or "[]"),
        exclude_list_ids=json.loads(c.exclude_list_ids or "[]"))


def _validate_refs(db: Session, business_id: str, audience: dict) -> None:
    inc, exc = audience["include"], audience["exclude"]
    checks = [(ContactList, inc["list_ids"] + exc["list_ids"], "List"),
              (Tag, inc["tag_ids"] + exc["tag_ids"], "Tag"),
              (Segment, inc["segment_ids"] + exc["segment_ids"], "Segment"),
              (EmailCampaign, exc["already_sent_campaign_ids"], "Campaign")]
    for model, ids, label in checks:
        for row_id in set(ids):
            if not db.query(model).filter_by(id=row_id, business_id=business_id).first():
                raise ValueError(f"{label} not found in this business: {row_id}")


def _cb_ids(db, business_id, condition=None) -> set[str]:
    q = (db.query(ContactBusiness.id)
         .join(Contact, Contact.id == ContactBusiness.contact_id)
         .filter(ContactBusiness.business_id == business_id,
                 ContactBusiness.deleted_at.is_(None),
                 Contact.deleted_at.is_(None), Contact.email.isnot(None)))
    if condition is not None:
        q = q.filter(condition)
    return {r[0] for r in q.all()}


def _member_ids(db, business_id, model, fk, ids) -> set[str]:
    if not ids:
        return set()
    return {r[0] for r in db.query(model.contact_business_id).filter(
        model.business_id == business_id, fk.in_(ids)).all()}


def _segment_ids(db, business_id, segment_ids) -> set[str]:
    from .routers.contacts import segment_condition  # lazy: avoids cycle
    out: set[str] = set()
    for seg_id in segment_ids:
        seg = db.query(Segment).filter_by(id=seg_id, business_id=business_id).first()
        if seg:
            out |= _cb_ids(db, business_id, segment_condition(json.loads(seg.rules)))
    return out


def _custom_condition_ids(db, business_id, conditions, match) -> set[str] | None:
    """None = no custom filter. Segment-style fields compile to SQL;
    custom:<key> fields are evaluated over stored values."""
    if not conditions:
        return None
    from .routers.contacts import segment_condition
    sql_conds = [c for c in conditions if not c["field"].startswith("custom:")]
    custom_conds = [c for c in conditions if c["field"].startswith("custom:")]
    sets = []
    if sql_conds:
        if match == "all":
            sets.append(_cb_ids(db, business_id,
                                segment_condition({"match": "all", "conditions": sql_conds})))
        else:
            sets.extend(_cb_ids(db, business_id,
                                segment_condition({"match": "all", "conditions": [c]}))
                        for c in sql_conds)
    for cond in custom_conds:
        key = cond["field"].split(":", 1)[1]
        field = (db.query(CustomField).filter_by(business_id=business_id, key=key).first()
                 or db.query(CustomField).filter_by(business_id=business_id, id=key).first())
        if not field:
            raise ValueError(f"Custom field not found in this business: {key}")
        rows = db.query(CustomFieldValue.contact_business_id,
                        CustomFieldValue.value).filter_by(
                            business_id=business_id, custom_field_id=field.id).all()
        matched = set()
        for cb_id, raw_value in rows:
            try:
                value = json.loads(raw_value) if raw_value is not None else None
            except ValueError:
                value = raw_value
            if _value_matches(value, cond["op"], cond["value"]):
                matched.add(cb_id)
        sets.append(matched)
    if not sets:
        return None
    return set.intersection(*sets) if match == "all" else set.union(*sets)


def _value_matches(value, op, expected) -> bool:
    if isinstance(value, list):
        return any(_value_matches(v, op, expected) for v in value)
    if op == "eq":
        return str(value).lower() == str(expected).lower() if value is not None else False
    if op == "neq":
        return str(value).lower() != str(expected).lower()
    if op == "contains":
        return str(expected).lower() in str(value or "").lower()
    if op == "in":
        return str(value).lower() in {str(v).lower() for v in (expected or [])}
    try:
        num, exp = float(value), float(expected)
    except (TypeError, ValueError):
        return False
    return num >= exp if op == "gte" else num <= exp


def resolve_audience(db: Session, business_id: str, audience: dict) -> dict:
    """Union of included sources, then lifecycle/custom filters (AND), then
    exclusions. Suppressed + non-subscribed are always removed. Breakdown
    buckets are mutually exclusive and sum with `final` to the union size;
    overlapping suppressed/unsubscribed totals are reported too."""
    audience = normalize_audience(audience)
    _validate_refs(db, business_id, audience)
    inc, exc = audience["include"], audience["exclude"]
    sources: list[set[str]] = []
    if inc["all_subscribed"] or not (inc["list_ids"] or inc["tag_ids"] or inc["segment_ids"]):
        sources.append(_cb_ids(db, business_id))
    if inc["list_ids"]:
        sources.append(_member_ids(db, business_id, ContactListMember,
                                   ContactListMember.list_id, inc["list_ids"]))
    if inc["tag_ids"]:
        sources.append(_member_ids(db, business_id, ContactTag,
                                   ContactTag.tag_id, inc["tag_ids"]))
    if inc["segment_ids"]:
        sources.append(_segment_ids(db, business_id, inc["segment_ids"]))
    union = set.union(*sources) if sources else set()
    duplicates_removed = sum(len(s) for s in sources) - len(union)

    excluded: set[str] = set()
    excluded |= _member_ids(db, business_id, ContactTag, ContactTag.tag_id, exc["tag_ids"])
    excluded |= _member_ids(db, business_id, ContactListMember,
                            ContactListMember.list_id, exc["list_ids"])
    excluded |= _segment_ids(db, business_id, exc["segment_ids"])
    already_sent_ids: set[str] = set()
    already_sent_emails: set[str] = set()
    if exc["already_sent_campaign_ids"]:
        rows = db.query(EmailSend.contact_business_id, EmailSend.to_email).filter(
            EmailSend.business_id == business_id,
            EmailSend.campaign_id.in_(exc["already_sent_campaign_ids"]),
            EmailSend.status.in_(["sent", "delivered"])).all()
        already_sent_ids = {r[0] for r in rows if r[0]}
        already_sent_emails = {(r[1] or "").lower() for r in rows}
    custom_ids = _custom_condition_ids(
        db, business_id, inc["custom_filter"]["conditions"],
        inc["custom_filter"]["match"])
    suppressed_emails = {(r[0] or "").lower() for r in db.query(Suppression.email)
                         .filter_by(business_id=business_id).all()}

    rows = []
    ids = sorted(union)
    for i in range(0, len(ids), 500):
        rows.extend(db.query(
            ContactBusiness.id, Contact.email, Contact.first_name,
            Contact.last_name, ContactBusiness.lifecycle_stage,
            ContactBusiness.email_status, ContactBusiness.created_at)
            .join(Contact, Contact.id == ContactBusiness.contact_id)
            .filter(ContactBusiness.id.in_(ids[i:i + 500])).all())
    rows.sort(key=lambda r: (r[6] or datetime.min.replace(tzinfo=timezone.utc), r[0]))

    breakdown = {"matched": len(union), "duplicates_removed": duplicates_removed,
                 "excluded_by_rules": 0, "already_sent": 0, "unsubscribed": 0,
                 "ineligible_status": 0, "suppressed": 0, "duplicate_email": 0,
                 "suppressed_total": 0, "unsubscribed_total": 0, "final": 0}
    recipients, seen_emails = [], set()
    for cb_id, email, first, last, lifecycle, status, _created in rows:
        email_l = (email or "").lower()
        if email_l in suppressed_emails:
            breakdown["suppressed_total"] += 1
        if status == "unsubscribed":
            breakdown["unsubscribed_total"] += 1
        if inc["lifecycle_stages"] and lifecycle not in inc["lifecycle_stages"]:
            breakdown["excluded_by_rules"] += 1
            continue
        if custom_ids is not None and cb_id not in custom_ids:
            breakdown["excluded_by_rules"] += 1
            continue
        if cb_id in excluded or lifecycle in exc["lifecycle_stages"]:
            breakdown["excluded_by_rules"] += 1
            continue
        if cb_id in already_sent_ids or email_l in already_sent_emails:
            breakdown["already_sent"] += 1
            continue
        if status == "unsubscribed":
            breakdown["unsubscribed"] += 1
            continue
        if email_l in suppressed_emails:
            breakdown["suppressed"] += 1
            continue
        if status != "subscribed":
            breakdown["ineligible_status"] += 1
            continue
        if email_l in seen_emails:
            breakdown["duplicate_email"] += 1
            continue
        seen_emails.add(email_l)
        recipients.append({"contact_business_id": cb_id, "email": email_l,
                           "name": f"{first or ''} {last or ''}".strip()})
    breakdown["final"] = len(recipients)
    breakdown["estimated_removed"] = breakdown["matched"] - breakdown["final"]
    return {"recipients": recipients, "breakdown": breakdown, "audience": audience}


# ---------------- snapshot / queue ----------------
def ensure_campaign_job(db: Session, campaign: EmailCampaign,
                        run_at: datetime) -> EmailJob:
    dedupe = f"job:campaign:{campaign.id}"
    job = db.query(EmailJob).filter_by(dedupe_key=dedupe).first()
    if not job:
        job = EmailJob(business_id=campaign.business_id, job_type="campaign_send",
                       payload=json.dumps({"campaign_id": campaign.id}),
                       dedupe_key=dedupe, run_at=run_at)
        db.add(job)
    else:
        job.status = "pending"
        job.run_at = run_at
        job.last_error = None
    return job


def _variant(campaign: EmailCampaign, cb_id: str) -> str:
    if not campaign.subject_b:
        return "A"
    dedupe = f"campaign:{campaign.id}:cb:{cb_id}"
    return "B" if int(hashlib.sha256(dedupe.encode()).hexdigest(), 16) % 100 \
        < campaign.ab_split_percent else "A"


def add_recipients(db: Session, campaign: EmailCampaign, account,
                   people: list[dict], times: list[datetime],
                   start_position: int = 0) -> int:
    """Insert queue rows + their EmailSend tracking rows. Existing
    campaign+contact/email rows are skipped (idempotent re-launch/refresh)."""
    existing_cb = {r[0] for r in db.query(CampaignRecipient.contact_business_id)
                   .filter_by(campaign_id=campaign.id).all() if r[0]}
    existing_email = {r[0] for r in db.query(CampaignRecipient.email)
                      .filter_by(campaign_id=campaign.id).all()}
    created = 0
    for i, (person, when) in enumerate(zip(people, times)):
        if person["contact_business_id"] in existing_cb \
                or person["email"] in existing_email:
            continue
        variant = _variant(campaign, person["contact_business_id"])
        send = EmailSend(
            business_id=campaign.business_id, campaign_id=campaign.id,
            sending_account_id=account.id if account else None,
            email_identity_id=account.email_identity_id if account else None,
            contact_business_id=person["contact_business_id"],
            to_email=person["email"], variant=variant,
            dedupe_key=f"campaign:{campaign.id}:cb:{person['contact_business_id']}",
            scheduled_for=when)
        db.add(send)
        db.flush()
        db.add(CampaignRecipient(
            business_id=campaign.business_id, campaign_id=campaign.id,
            contact_business_id=person["contact_business_id"],
            email=person["email"], name=person["name"], status="pending",
            scheduled_for=when, position=start_position + i, variant=variant,
            email_send_id=send.id))
        existing_cb.add(person["contact_business_id"])
        existing_email.add(person["email"])
        created += 1
    return created


def snapshot_campaign(db: Session, campaign: EmailCampaign, account,
                      *, at: datetime | None = None,
                      account_cap_for_date=None) -> dict:
    """Resolve + freeze the audience into the recipient queue with computed
    scheduled_for times. Safe to call again: existing recipients are kept."""
    at = _aware(at) or now()
    resolved = resolve_audience(db, campaign.business_id,
                                audience_from_campaign(campaign))
    people = resolved["recipients"]
    existing = db.query(CampaignRecipient).filter_by(campaign_id=campaign.id).count()
    if existing:
        return {"created": 0, "total": existing, "breakdown": resolved["breakdown"],
                "already_snapshotted": True}
    plan = plan_from_campaign(campaign)
    times = compute_schedule(len(people), plan, at=at,
                             account_cap_for_date=account_cap_for_date)
    created = add_recipients(db, campaign, account, people, times)
    campaign.audience_count = created
    campaign.audience_snapshot_at = at
    return {"created": created, "total": created,
            "breakdown": resolved["breakdown"], "already_snapshotted": False,
            "summary": schedule_summary(len(people), plan, at=at,
                                        account_cap_for_date=account_cap_for_date)}


def campaign_progress(db: Session, campaign: EmailCampaign) -> dict:
    rows = db.query(CampaignRecipient.status, func.count(CampaignRecipient.id)) \
        .filter_by(campaign_id=campaign.id).group_by(CampaignRecipient.status).all()
    by_status = {r[0]: r[1] for r in rows}
    total = sum(by_status.values()) or campaign.audience_count or 0
    sent = sum(by_status.get(s, 0) for s in ("sent", "delivered", "bounced", "complained"))
    remaining = by_status.get("pending", 0) + by_status.get("sending", 0)
    next_batch = db.query(func.min(CampaignRecipient.scheduled_for)).filter(
        CampaignRecipient.campaign_id == campaign.id,
        CampaignRecipient.status == "pending").scalar()
    eta = db.query(func.max(CampaignRecipient.scheduled_for)).filter(
        CampaignRecipient.campaign_id == campaign.id,
        CampaignRecipient.status == "pending").scalar()
    done = total - remaining
    return {"total": total, "sent": sent, "remaining": remaining,
            "by_status": by_status,
            "percent": round(100 * done / total, 1) if total else 0,
            "next_batch_at": _aware(next_batch).isoformat() if next_batch else None,
            "eta_finish_at": _aware(eta).isoformat() if eta else None}


def parse_user_agent(ua: str | None) -> tuple[str, str]:
    """(device, client) from a tracking-request user agent; best-effort."""
    s = (ua or "").lower()
    if not s:
        return "unknown", "unknown"
    if "ipad" in s or "tablet" in s:
        device = "tablet"
    elif any(x in s for x in ("iphone", "android", "mobile")):
        device = "mobile"
    else:
        device = "desktop"
    clients = [("apple mail", ("applemail", "apple mail", "cfnetwork")),
               ("gmail", ("gmail", "googlemail")),
               ("outlook", ("outlook", "microsoft office", "ms-office")),
               ("yahoo mail", ("yahoo",)),
               ("thunderbird", ("thunderbird",)),
               ("chrome", ("chrome", "chromium")),
               ("safari", ("safari",)),
               ("firefox", ("firefox",)),
               ("edge", ("edg/",))]
    client = next((name for name, needles in clients
                   if any(n in s for n in needles)), "other")
    return device, client
