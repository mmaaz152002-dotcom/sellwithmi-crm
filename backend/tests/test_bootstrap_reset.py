"""Fresh-start: no auto-seed on deploy, bootstrap defaults-only, reset wipe."""
import os
import pathlib
import tempfile

# Must precede app imports: app.db binds its engine at import time, and this
# file sorts before test_foundation which sets the shared test DATABASE_URL.
os.environ.setdefault(
    "DATABASE_URL",
    "sqlite:///" + tempfile.NamedTemporaryFile(suffix=".db", delete=False).name)
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app import reset_fresh
from app.bootstrap import bootstrap
from app.config import Settings
from app.models import (Base, Business, Company, Contact, ContactBusiness, Deal,
                        Expense, FinanceCategory, Membership, Pipeline,
                        PipelineStage, Product, Tag, User)

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _settings():
    return Settings(seed_owner_email="owner@test.hu", seed_owner_name="Owner",
                    seed_owner_password="TestPass123!")


def test_deployment_never_seeds_or_deletes():
    entry = (ROOT / "backend/docker-entrypoint.sh").read_text()
    assert "app.seed" not in entry and "reset_fresh" not in entry
    assert "RUN_SEED" not in entry and "alembic upgrade head" in entry
    for name in ("docker-compose.yml", "docker-compose.prod.yml",
                 "docker-compose.easypanel.yml", ".env.example"):
        text = (ROOT / name).read_text()
        assert "RUN_SEED" not in text and "app.seed" not in text, name
    assert not (ROOT / "backend/app/seed.py").exists()
    assert not (ROOT / "backend/app/remove_sample_data.py").exists()


def test_bootstrap_creates_no_sample_records(tmp_path):
    db = _db(tmp_path)
    bootstrap(db, _settings())
    bootstrap(db, _settings())  # idempotent
    assert db.query(User).count() == 1
    assert db.query(Business).count() == 3
    assert db.query(Membership).filter_by(role="admin").count() == 3
    assert db.query(Pipeline).count() == 5
    assert db.query(PipelineStage).count() > 0
    assert db.query(FinanceCategory).count() > 0
    for model in (Contact, Company, ContactBusiness, Deal, Product, Tag, Expense):
        assert db.query(model).count() == 0, model.__name__


def test_reset_dry_run_and_wipe_keeps_login_and_defaults(tmp_path):
    db = _db(tmp_path)
    owner = bootstrap(db, _settings())
    kh = db.query(Business).filter_by(slug="khutbif-ai").first()
    pipe = db.query(Pipeline).filter_by(business_id=kh.id, is_default=True).first()
    stage = db.query(PipelineStage).filter_by(pipeline_id=pipe.id).first()
    company = Company(business_id=kh.id, name="Sample Co")
    contact = Contact(first_name="A", email="a@sample.example")
    db.add_all([company, contact])
    db.flush()
    cb = ContactBusiness(business_id=kh.id, contact_id=contact.id,
                         company_id=company.id, source="sample_seed")
    db.add(cb)
    db.flush()
    db.add_all([
        Deal(business_id=kh.id, pipeline_id=pipe.id, stage_id=stage.id,
             contact_business_id=cb.id, title="Sample deal", source="sample_seed"),
        Product(business_id=kh.id, name="Sample plan"),
        Tag(business_id=kh.id, name="Sample"),
        Expense(business_id=kh.id, category="Hosting/Software",
                amount_minor=2000, currency="EUR", source="sample_seed"),
    ])
    db.commit()

    before = reset_fresh.counts(db)
    assert before["contacts"] == 1 and before["deals"] == 1
    assert db.query(Contact).count() == 1  # dry-run counts delete nothing

    reset_fresh.reset(db)
    db.commit()
    assert reset_fresh.counts(db) == {}
    assert db.query(User).filter_by(id=owner.id).first() is not None
    assert db.query(Business).count() == 3
    assert db.query(Membership).count() == 3
    assert db.query(Pipeline).count() == 5
    assert db.query(FinanceCategory).count() > 0
    for model in (Contact, Company, Deal, Product, Tag, Expense):
        assert db.query(model).count() == 0, model.__name__
