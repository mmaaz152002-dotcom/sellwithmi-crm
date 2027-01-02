"""Manual first-run bootstrap. Usage: python -m app.bootstrap

Creates ONLY the owner (SEED_OWNER_* env), the 3 businesses, owner
memberships and essential defaults (default pipelines/stages, exit
reasons, finance categories). No sample records. NEVER run automatically:
deployment entrypoint runs migrations only.
"""
import re

from .config import get_settings
from .db import Base, SessionLocal, engine
from .models import Business, ExitReason, Membership, Pipeline, PipelineStage, User
from .security import hash_password

BUSINESSES = ["Khutbif AI", "Sellwithmi", "Agency Services"]

_SALES_STAGES = [("New Lead", "#9CA3AF", 10, False, False), ("Contacted", "#3B82F6", 25, False, False),
                 ("Demo Booked", "#8B5CF6", 55, False, False), ("Trial", "#14B8A6", 75, False, False),
                 ("Proposal Sent", "#6366F1", 85, False, False), ("Won", "#00B14F", 100, True, False),
                 ("Lost", "#DC2626", 0, False, True)]
_OUTREACH_STAGES = [("New Lead", "#9CA3AF", 10, False, False), ("Contacted", "#3B82F6", 20, False, False),
                    ("Replied", "#06B6D4", 35, False, False), ("Interested", "#F59E0B", 50, False, False),
                    ("Demo Booked", "#8B5CF6", 65, False, False), ("Trial", "#14B8A6", 80, False, False),
                    ("Proposal Sent", "#6366F1", 85, False, False), ("Negotiation", "#EC4899", 90, False, False),
                    ("Won", "#00B14F", 100, True, False), ("Lost", "#DC2626", 0, False, True)]
_CLIENT_STAGES = [("New Lead", "#9CA3AF", 10, False, False), ("Discovery", "#3B82F6", 30, False, False),
                  ("Proposal Sent", "#6366F1", 60, False, False), ("Negotiation", "#EC4899", 85, False, False),
                  ("Won", "#00B14F", 100, True, False), ("Lost", "#DC2626", 0, False, True)]

DEFAULT_PIPELINES = {
    "khutbif-ai": [("Mosque Outreach", _OUTREACH_STAGES, True), ("Inbound Trials", _SALES_STAGES, False)],
    "sellwithmi": [("Sellwithmi Sales", _SALES_STAGES, True)],
    "agency-services": [("New Clients", _CLIENT_STAGES, True), ("Upsells", _SALES_STAGES, False)],
}


def ensure_defaults(db, business: Business) -> None:
    """Essential defaults only: pipelines/stages, exit reasons, finance categories."""
    from .finance_ledger import ensure_default_categories
    from .routers.deals import DEFAULT_EXIT_REASONS

    for name, stages, is_default in DEFAULT_PIPELINES.get(business.slug, []):
        if db.query(Pipeline).filter_by(business_id=business.id, name=name).first():
            continue
        pipe = Pipeline(business_id=business.id, name=name, is_default=is_default)
        db.add(pipe)
        db.flush()
        for idx, (sname, color, prob, won, lost) in enumerate(stages):
            db.add(PipelineStage(business_id=business.id, pipeline_id=pipe.id, name=sname,
                                 color=color, sort_order=idx, probability=prob,
                                 is_won=won, is_lost=lost, stale_after_days=14))
    for idx, (name, cat) in enumerate(DEFAULT_EXIT_REASONS):
        if not db.query(ExitReason).filter_by(business_id=business.id, name=name).first():
            db.add(ExitReason(business_id=business.id, name=name, category=cat, sort_order=idx))
    ensure_default_categories(db, business.id)


def bootstrap(db, settings=None) -> User:
    s = settings or get_settings()
    user = db.query(User).filter_by(email=s.seed_owner_email.lower()).first()
    if not user:
        user = User(name=s.seed_owner_name, email=s.seed_owner_email.lower(),
                    password_hash=hash_password(s.seed_owner_password),
                    role_key="admin", business_access_all=True)
        db.add(user)
        db.flush()
        print(f"created owner {user.email}")
    for name in BUSINESSES:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        b = db.query(Business).filter_by(slug=slug).first()
        if not b:
            b = Business(name=name, slug=slug)
            db.add(b)
            db.flush()
            print(f"created business {name}")
        if not db.query(Membership).filter_by(user_id=user.id, business_id=b.id).first():
            db.add(Membership(user_id=user.id, business_id=b.id, role=user.role_key))
        ensure_defaults(db, b)
    from .users_service import ensure_default_roles
    ensure_default_roles(db)
    db.commit()
    print("bootstrap complete (owner + businesses + defaults, no sample data)")
    return user


def main():
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        bootstrap(db)
    finally:
        db.close()


if __name__ == "__main__":
    main()
