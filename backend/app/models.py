import uuid
from datetime import datetime, timezone
from sqlalchemy import (Boolean, CheckConstraint, DateTime, Float, ForeignKey,
                        Index, Integer, JSON, String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base

def uid(): return str(uuid.uuid4())
def now(): return datetime.now(timezone.utc)

class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    totp_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_recovery_hashes: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list of sha256 hashes
    # Users module (0027): one global role; business access is per user
    # (all businesses by default, else Membership rows = allowed set).
    role_key: Mapped[str] = mapped_column(String(50), default="viewer", index=True)
    business_access_all: Mapped[bool] = mapped_column(Boolean, default=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    memberships = relationship("Membership", back_populates="user", cascade="all, delete-orphan")

class UserRole(Base):
    """Configurable role: permission keys JSON (see permissions.py)."""
    __tablename__ = "user_roles"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    key: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), default="")
    permissions: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=99)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class Business(Base):
    __tablename__ = "businesses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    color: Mapped[str] = mapped_column(String(7), default="#00B14F")
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Budapest")
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    memberships = relationship("Membership", back_populates="business", cascade="all, delete-orphan")

class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "business_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(50), default="viewer")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    user = relationship("User", back_populates="memberships")
    business = relationship("Business", back_populates="memberships")

class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class ActionToken(Base):
    """Password-reset and invite tokens; only SHA-256 hash is stored."""
    __tablename__ = "action_tokens"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    kind: Mapped[str] = mapped_column(String(30), index=True)  # password_reset | invite
    email: Mapped[str] = mapped_column(String(320), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    business_id: Mapped[str | None] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), nullable=True)
    role: Mapped[str | None] = mapped_column(String(50), nullable=True)
    invited_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    data: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON invite payload (business access)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    action: Mapped[str] = mapped_column(String(100), index=True)
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

# ---- Phase 3: contacts & companies ----
class Contact(Base):
    """Person stored once globally; per-business state lives on ContactBusiness."""
    __tablename__ = "contacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    first_name: Mapped[str] = mapped_column(String(120), default="")
    last_name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str | None] = mapped_column(String(320), unique=True, index=True, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), index=True, nullable=True)
    whatsapp: Mapped[str | None] = mapped_column(String(50), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    country: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    language: Mapped[str | None] = mapped_column(String(40), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    website: Mapped[str | None] = mapped_column(String(300), nullable=True)
    linkedin: Mapped[str | None] = mapped_column(String(300), nullable=True)
    socials: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON object
    avatar_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (UniqueConstraint("business_id", "domain", name="uq_company_business_domain"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(240), index=True)
    domain: Mapped[str | None] = mapped_column(String(240), index=True, nullable=True)
    industry: Mapped[str | None] = mapped_column(String(160), nullable=True)
    size: Mapped[str | None] = mapped_column(String(60), nullable=True)
    country: Mapped[str | None] = mapped_column(String(120), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    website: Mapped[str | None] = mapped_column(String(300), nullable=True)
    vat_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    billing_name: Mapped[str | None] = mapped_column(String(240), nullable=True)
    billing_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    billing_address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(160), index=True, nullable=True)
    external_source: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class ContactBusiness(Base):
    __tablename__ = "contact_businesses"
    __table_args__ = (UniqueConstraint("business_id", "contact_id", name="uq_cb_business_contact"),
                      UniqueConstraint("business_id", "external_source", "external_id", name="uq_cb_external"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[str] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    company_role: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lifecycle_stage: Mapped[str] = mapped_column(String(30), default="lead", index=True)
    lead_score: Mapped[int] = mapped_column(Integer, default=0, index=True)
    email_status: Mapped[str] = mapped_column(String(30), default="subscribed", index=True)
    consent_status: Mapped[str] = mapped_column(String(30), default="unknown")
    consent_source: Mapped[str | None] = mapped_column(String(160), nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    source: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(160), index=True, nullable=True)
    external_source: Mapped[str | None] = mapped_column(String(80), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    contact = relationship("Contact")
    company = relationship("Company")

class Tag(Base):
    __tablename__ = "tags"; __table_args__ = (UniqueConstraint("business_id", "name", name="uq_tag_business_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120)); color: Mapped[str] = mapped_column(String(7), default="#00B14F")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class ContactList(Base):
    __tablename__ = "contact_lists"; __table_args__ = (UniqueConstraint("business_id", "name", name="uq_list_business_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160)); description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class ContactTag(Base):
    __tablename__ = "contact_tags"; __table_args__ = (UniqueConstraint("contact_business_id", "tag_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    contact_business_id: Mapped[str] = mapped_column(ForeignKey("contact_businesses.id", ondelete="CASCADE"), index=True)
    tag_id: Mapped[str] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), index=True)

class ContactListMember(Base):
    __tablename__ = "contact_list_members"; __table_args__ = (UniqueConstraint("contact_business_id", "list_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    contact_business_id: Mapped[str] = mapped_column(ForeignKey("contact_businesses.id", ondelete="CASCADE"), index=True)
    list_id: Mapped[str] = mapped_column(ForeignKey("contact_lists.id", ondelete="CASCADE"), index=True)

class CustomField(Base):
    __tablename__ = "custom_fields"; __table_args__ = (UniqueConstraint("business_id", "key", name="uq_cf_business_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(80)); label: Mapped[str] = mapped_column(String(160))
    field_type: Mapped[str] = mapped_column(String(30))  # text|number|date|dropdown|multi_select|checkbox|url|currency
    options: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class CustomFieldValue(Base):
    __tablename__ = "custom_field_values"; __table_args__ = (UniqueConstraint("contact_business_id", "custom_field_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    contact_business_id: Mapped[str] = mapped_column(ForeignKey("contact_businesses.id", ondelete="CASCADE"), index=True)
    custom_field_id: Mapped[str] = mapped_column(ForeignKey("custom_fields.id", ondelete="CASCADE"), index=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON-encoded value

class Segment(Base):
    __tablename__ = "segments"; __table_args__ = (UniqueConstraint("business_id", "name", name="uq_segment_business_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160)); rules: Mapped[str] = mapped_column(Text)  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class TimelineEvent(Base):
    __tablename__ = "timeline_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="CASCADE"), index=True, nullable=True)
    company_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    event_type: Mapped[str] = mapped_column(String(60), index=True)
    title: Mapped[str] = mapped_column(String(300)); details: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class Note(Base):
    __tablename__ = "notes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    contact_business_id: Mapped[str] = mapped_column(ForeignKey("contact_businesses.id", ondelete="CASCADE"), index=True)
    author_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    body: Mapped[str] = mapped_column(Text); pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class LeadForm(Base):
    __tablename__ = "lead_forms"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    fields: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of field keys
    tag_ids: Mapped[str] = mapped_column(Text, default="[]"); list_ids: Mapped[str] = mapped_column(Text, default="[]")
    double_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class FormSubmission(Base):
    __tablename__ = "form_submissions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    form_id: Mapped[str] = mapped_column(ForeignKey("lead_forms.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    payload: Mapped[str] = mapped_column(Text); utm: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="accepted")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

# ---- Phase 4: products, pipelines, deals ----
class Product(Base):
    __tablename__ = "products"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    product_type: Mapped[str] = mapped_column(String(30), default="saas_plan")  # saas_plan|service|one_time|retainer|hourly|add_on
    pricing_model: Mapped[str] = mapped_column(String(20), default="monthly")  # one_time|monthly|yearly|hourly|usage
    price_minor: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    setup_fee_minor: Mapped[int] = mapped_column(Integer, default=0)
    trial_days: Mapped[int] = mapped_column(Integer, default=0)
    vat_rate_bps: Mapped[int] = mapped_column(Integer, default=0)  # basis points, e.g. 2700 = 27%
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    external_price_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class Pipeline(Base):
    __tablename__ = "pipelines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|archived
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stages = relationship("PipelineStage", back_populates="pipeline", cascade="all, delete-orphan", order_by="PipelineStage.sort_order")

class PipelineStage(Base):
    __tablename__ = "pipeline_stages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    pipeline_id: Mapped[str] = mapped_column(ForeignKey("pipelines.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    color: Mapped[str] = mapped_column(String(7), default="#9CA3AF")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    probability: Mapped[int] = mapped_column(Integer, default=10)
    is_won: Mapped[bool] = mapped_column(Boolean, default=False)
    is_lost: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_after_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    pipeline = relationship("Pipeline", back_populates="stages")

class ExitReason(Base):
    __tablename__ = "exit_reasons"
    __table_args__ = (UniqueConstraint("business_id", "name", name="uq_exit_reason_business_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(40), default="other", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Deal(Base):
    __tablename__ = "deals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    pipeline_id: Mapped[str] = mapped_column(ForeignKey("pipelines.id", ondelete="RESTRICT"), index=True)
    stage_id: Mapped[str] = mapped_column(ForeignKey("pipeline_stages.id", ondelete="RESTRICT"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open|won|lost|disqualified|archived
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    probability: Mapped[int] = mapped_column(Integer, default=10)
    expected_close_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    next_action: Mapped[str | None] = mapped_column(String(300), nullable=True)
    next_action_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage_entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    won_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    won_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Phase 5/10 hooks set when won; no finance/project records are faked here.
    subscription_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    project_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Won-deal payment state (migration 0024): unpaid|partial|paid. The money
    # itself lives in Payment rows (source='deal' / deal invoices); these
    # columns are the deal-level status/method/date shown in the pipeline.
    payment_status: Mapped[str] = mapped_column(String(20), default="unpaid", index=True)
    payment_method: Mapped[str | None] = mapped_column(String(30), nullable=True)  # bank_transfer|cash|card|manual
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_reason_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    exit_category: Mapped[str | None] = mapped_column(String(40), index=True, nullable=True)
    exit_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    line_items = relationship("DealLineItem", back_populates="deal", cascade="all, delete-orphan")

class DealLineItem(Base):
    __tablename__ = "deal_line_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(240))  # snapshot
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price_minor: Mapped[int] = mapped_column(Integer, default=0)  # snapshot
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    interval: Mapped[str] = mapped_column(String(20), default="monthly")  # one_time|monthly|yearly|hourly|usage
    discount_percent: Mapped[int] = mapped_column(Integer, default=0)
    setup_fee_minor: Mapped[int] = mapped_column(Integer, default=0)
    trial_days: Mapped[int] = mapped_column(Integer, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deal = relationship("Deal", back_populates="line_items")

class DealStageHistory(Base):
    """Immutable: rows are only inserted, never updated/deleted by app code."""
    __tablename__ = "deal_stage_history"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), index=True)
    pipeline_id: Mapped[str] = mapped_column(String(36), index=True)
    from_stage_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    to_stage_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    from_stage_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    to_stage_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)  # time in previous stage
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class DealExit(Base):
    """One row per exit (lost/disqualified/archived/deleted); feeds funnel + AI summary."""
    __tablename__ = "deal_exits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), index=True)
    exit_type: Mapped[str] = mapped_column(String(20), index=True)  # lost|disqualified|archived|deleted
    exit_stage_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    exit_stage_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    reason_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reason_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    competitor: Mapped[str | None] = mapped_column(String(200), nullable=True)
    follow_up_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class DealTag(Base):
    __tablename__ = "deal_tags"; __table_args__ = (UniqueConstraint("deal_id", "tag_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), index=True)
    tag_id: Mapped[str] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), index=True)

class DealNote(Base):
    __tablename__ = "deal_notes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), index=True)
    author_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class DealActivity(Base):
    __tablename__ = "deal_activities"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.id", ondelete="CASCADE"), index=True)
    activity_type: Mapped[str] = mapped_column(String(30), default="follow_up")  # call|email|meeting|follow_up|task|other
    title: Mapped[str] = mapped_column(String(300))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

# ---- Phase 5: subscriptions, invoices, payments, expenses ----
class Subscription(Base):
    """Recurring billing agreement; price fields are snapshots (catalog changes
    never rewrite an existing subscription). Money = minor units + currency."""
    __tablename__ = "subscriptions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)  # salesperson
    name: Mapped[str] = mapped_column(String(240))  # plan name snapshot
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # trial|active|past_due|paused|cancelled
    interval: Mapped[str] = mapped_column(String(20), default="monthly")  # monthly|yearly
    unit_price_minor: Mapped[int] = mapped_column(Integer, default=0)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    discount_percent: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    vat_rate_bps: Mapped[int] = mapped_column(Integer, default=0)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    trial_end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_billing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    external_subscription_id: Mapped[str | None] = mapped_column(String(160), index=True, nullable=True)  # Stripe later
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)  # manual|won_deal|sample_seed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class SubscriptionEvent(Base):
    """History + dunning records for a subscription (append-only)."""
    __tablename__ = "subscription_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    subscription_id: Mapped[str] = mapped_column(ForeignKey("subscriptions.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(40), index=True)  # created|paused|resumed|cancelled|plan_changed|payment_failed|dunning|renewed|trial_ended
    details: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class InvoiceSequence(Base):
    """Per-business invoice numbering counter (locked row on allocation)."""
    __tablename__ = "invoice_sequences"
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True)
    next_number: Mapped[int] = mapped_column(Integer, default=1)

class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("business_id", "number", name="uq_invoice_business_number"),
                      UniqueConstraint("business_id", "subscription_id", "period_start",
                                       name="uq_invoice_renewal_period"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    subscription_id: Mapped[str | None] = mapped_column(ForeignKey("subscriptions.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft|sent|partially_paid|paid|overdue|void|refunded
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    issue_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # renewal idempotency
    subtotal_minor: Mapped[int] = mapped_column(Integer, default=0)
    vat_minor: Mapped[int] = mapped_column(Integer, default=0)
    total_minor: Mapped[int] = mapped_column(Integer, default=0)
    amount_paid_minor: Mapped[int] = mapped_column(Integer, default=0)  # cached from payments (net of refunds)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)  # manual|won_deal|renewal|sample_seed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    line_items = relationship("InvoiceLineItem", back_populates="invoice", cascade="all, delete-orphan")

class InvoiceLineItem(Base):
    __tablename__ = "invoice_line_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), index=True, nullable=True)
    subscription_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(300))  # snapshot
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price_minor: Mapped[int] = mapped_column(Integer, default=0)  # snapshot, net of VAT
    discount_percent: Mapped[int] = mapped_column(Integer, default=0)
    vat_rate_bps: Mapped[int] = mapped_column(Integer, default=0)
    line_subtotal_minor: Mapped[int] = mapped_column(Integer, default=0)
    line_vat_minor: Mapped[int] = mapped_column(Integer, default=0)
    line_total_minor: Mapped[int] = mapped_column(Integer, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    invoice = relationship("Invoice", back_populates="line_items")

class Payment(Base):
    """Source of truth for collected revenue. Refunds are separate rows with
    status='refunded' and refund_of_payment_id set; collected = succeeded - refunded."""
    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("business_id", "external_id", name="uq_payment_business_external"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[str | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"), index=True, nullable=True)
    subscription_id: Mapped[str | None] = mapped_column(ForeignKey("subscriptions.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)  # salesperson attribution
    amount_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    method: Mapped[str] = mapped_column(String(30), default="manual")  # card|bank_transfer|cash|stripe|manual
    status: Mapped[str] = mapped_column(String(20), default="succeeded", index=True)  # succeeded|failed|pending|refunded|void
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    external_id: Mapped[str | None] = mapped_column(String(160), index=True, nullable=True)
    refund_of_payment_id: Mapped[str | None] = mapped_column(ForeignKey("payments.id", ondelete="SET NULL"), index=True, nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Ledger annotation fields (migration 0013): category/account are editable
    # even on automatic payments; counterparty/recurring only on manual rows.
    category: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    account: Mapped[str | None] = mapped_column(String(200), index=True, nullable=True)
    counterparty: Mapped[str | None] = mapped_column(String(200), nullable=True)
    recurring_interval: Mapped[str] = mapped_column(String(20), default="none")  # none|monthly|yearly
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class FinanceCategory(Base):
    """Managed ledger category per business. Entries keep the category as
    text, so deleting/renaming a category never deletes or rewrites entries.
    Defaults are lazy-seeded (finance_ledger.ensure_default_categories) and
    are NOT sample data (source='default', kept by sample removal)."""
    __tablename__ = "finance_categories"
    __table_args__ = (UniqueConstraint("business_id", "kind", "name_normalized",
                                       name="uq_finance_category_business_kind_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    name_normalized: Mapped[str] = mapped_column(String(120), index=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # income|expense
    color: Mapped[str | None] = mapped_column(String(7), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)  # default|manual|ledger|import
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class Expense(Base):
    __tablename__ = "expenses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(120), index=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)  # ledger description
    vendor: Mapped[str | None] = mapped_column(String(200), nullable=True)  # ledger counterparty
    account: Mapped[str | None] = mapped_column(String(200), index=True, nullable=True)  # Source column
    status: Mapped[str] = mapped_column(String(20), default="paid", index=True)  # paid|pending|overdue
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    method: Mapped[str | None] = mapped_column(String(30), nullable=True)
    amount_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    expense_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    recurring_interval: Mapped[str] = mapped_column(String(20), default="none")  # none|monthly|yearly
    project_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)  # Phase 10 profitability link
    receipt_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

# ---- Phase 7: email sending (accounts, campaigns, cold sequences) ----
class SendingAccount(Base):
    """SMTP sending account per business. Password stored Fernet-encrypted,
    never returned by the API (only has_password)."""
    __tablename__ = "sending_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    provider: Mapped[str] = mapped_column(String(30), default="smtp")  # smtp (SES/Resend adapters later)
    host: Mapped[str] = mapped_column(String(240), default="localhost")
    port: Mapped[int] = mapped_column(Integer, default=1025)
    username: Mapped[str | None] = mapped_column(String(240), nullable=True)
    password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    use_tls: Mapped[bool] = mapped_column(Boolean, default=False)
    use_ssl: Mapped[bool] = mapped_column(Boolean, default=False)
    from_name: Mapped[str] = mapped_column(String(160), default="")
    from_email: Mapped[str] = mapped_column(String(320))
    reply_to: Mapped[str | None] = mapped_column(String(320), nullable=True)
    daily_limit: Mapped[int] = mapped_column(Integer, default=50)
    warmup_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    warmup_start_cap: Mapped[int] = mapped_column(Integer, default=10)
    warmup_daily_increment: Mapped[int] = mapped_column(Integer, default=5)
    warmup_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    health_status: Mapped[str] = mapped_column(String(20), default="unknown", index=True)  # unknown|ok|error|disabled
    health_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    # Email connections (migration 0014): this row may be a per-business
    # shadow of a global EmailIdentity so the Phase 7 engine keeps working.
    email_connection_id: Mapped[str | None] = mapped_column(ForeignKey("email_connections.id", ondelete="SET NULL"), index=True, nullable=True)
    email_identity_id: Mapped[str | None] = mapped_column(ForeignKey("email_identities.id", ondelete="SET NULL"), index=True, nullable=True)
    signature: Mapped[str | None] = mapped_column(Text, nullable=True)
    region: Mapped[str | None] = mapped_column(String(40), nullable=True)
    configuration_set: Mapped[str | None] = mapped_column(String(120), nullable=True)
    ses_access_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    ses_secret_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class SendingDomain(Base):
    __tablename__ = "sending_domains"
    __table_args__ = (UniqueConstraint("business_id", "domain", name="uq_domain_business"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(240))
    dkim_selector: Mapped[str] = mapped_column(String(80), default="default")
    spf_status: Mapped[str] = mapped_column(String(20), default="unknown")  # unknown|ok|missing|error
    dkim_status: Mapped[str] = mapped_column(String(20), default="unknown")
    dmarc_status: Mapped[str] = mapped_column(String(20), default="unknown")
    spf_record: Mapped[str | None] = mapped_column(Text, nullable=True)
    dkim_record: Mapped[str | None] = mapped_column(Text, nullable=True)
    dmarc_record: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class EmailTemplate(Base):
    """Per-business template. visibility=private is visible only to its
    creator (invisible + 404 to everyone else, incl. owner/admin);
    visibility=shared is visible to email/inbox members of the business.
    purpose (reply|campaign|general) is authoritative; category stays a
    free-form label (legacy values map to purpose in migration 0015)."""
    __tablename__ = "email_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(500), default="")
    body_html: Mapped[str] = mapped_column(Text, default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(60), default="general")
    visibility: Mapped[str] = mapped_column(String(20), default="shared", index=True)  # private|shared
    purpose: Mapped[str] = mapped_column(String(20), default="general", index=True)  # reply|campaign|general
    variables: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of {{variable}} names used
    design_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # block-editor design; body_html/text are its compiled output
    preheader: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class BusinessEmailFooter(Base):
    """One email footer per business, appended server-side exactly once
    (after the signature, before any unsubscribe footer) on inbox,
    campaign, sequence and automation sends. links is JSON
    [{label,url}, ...]."""
    __tablename__ = "business_email_footers"
    __table_args__ = (UniqueConstraint("business_id", name="uq_business_email_footer_business"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    body_html: Mapped[str] = mapped_column(Text, default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    logo_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    links: Mapped[str] = mapped_column(Text, default="[]")  # JSON [{label,url}]
    legal_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    design_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # lite block-editor design
    updated_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class UserBusinessSignature(Base):
    """A user's own signature for one business. If a row exists it governs:
    enabled + non-empty is used, disabled/empty means no signature. With no
    row, the sending identity's signature is the fallback (never both)."""
    __tablename__ = "user_business_signatures"
    __table_args__ = (UniqueConstraint("business_id", "user_id",
                                       name="uq_user_business_signature"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    body_html: Mapped[str] = mapped_column(Text, default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    design_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # lite block-editor design
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class Suppression(Base):
    """Per-business do-not-email list; checked before EVERY send."""
    __tablename__ = "email_suppressions"
    __table_args__ = (UniqueConstraint("business_id", "email", name="uq_suppression_business_email"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    reason: Mapped[str] = mapped_column(String(30), index=True)  # unsubscribe|bounce|complaint|manual
    details: Mapped[str | None] = mapped_column(String(500), nullable=True)
    contact_business_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    campaign_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class EmailCampaign(Base):
    __tablename__ = "email_campaigns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft|scheduled|sending|sent|paused|cancelled
    sending_account_id: Mapped[str | None] = mapped_column(ForeignKey("sending_accounts.id", ondelete="SET NULL"), index=True, nullable=True)
    email_identity_id: Mapped[str | None] = mapped_column(ForeignKey("email_identities.id", ondelete="SET NULL"), index=True, nullable=True)
    template_id: Mapped[str | None] = mapped_column(ForeignKey("email_templates.id", ondelete="SET NULL"), nullable=True)
    subject: Mapped[str] = mapped_column(String(500), default="")
    subject_b: Mapped[str | None] = mapped_column(String(500), nullable=True)  # A/B subject test
    ab_split_percent: Mapped[int] = mapped_column(Integer, default=50)  # % receiving variant B
    body_html: Mapped[str] = mapped_column(Text, default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    design_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    preheader: Mapped[str | None] = mapped_column(String(200), nullable=True)
    audience_type: Mapped[str] = mapped_column(String(20), default="all_subscribed")  # all_subscribed|list|tag|segment
    audience_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    exclude_tag_ids: Mapped[str] = mapped_column(Text, default="[]")  # JSON
    exclude_list_ids: Mapped[str] = mapped_column(Text, default="[]")
    track_opens: Mapped[bool] = mapped_column(Boolean, default=True)
    track_clicks: Mapped[bool] = mapped_column(Boolean, default=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Professional campaign wizard + paced sending (migration 0020).
    # audience_json is the full builder; audience_type/id/exclude_* stay as
    # the legacy mirror. Snapshot freezes recipients at launch; dynamic
    # re-resolves while sending.
    audience_json: Mapped[str] = mapped_column(Text, default="{}")
    audience_mode: Mapped[str] = mapped_column(String(20), default="snapshot")  # snapshot|dynamic
    audience_count: Mapped[int] = mapped_column(Integer, default=0)
    audience_snapshot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    send_mode: Mapped[str] = mapped_column(String(20), default="immediate")  # immediate|scheduled|paced
    pace_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pace_start_date: Mapped[str | None] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD local
    pace_time: Mapped[str] = mapped_column(String(5), default="09:00")  # HH:MM local
    pace_timezone: Mapped[str] = mapped_column(String(64), default="Europe/Budapest")
    pace_weekdays_only: Mapped[bool] = mapped_column(Boolean, default=False)
    pace_spread_hours: Mapped[float] = mapped_column(Float, default=0)  # 0 = burst
    pace_ramp_amount: Mapped[int] = mapped_column(Integer, default=0)
    pace_ramp_percent: Mapped[int] = mapped_column(Integer, default=0)
    pace_cap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    test_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    test_sent_to: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class CampaignRecipient(Base):
    """Paced campaign queue: one row per snapshotted recipient with its
    computed scheduled_for. Unique campaign+contact and campaign+email make
    launch/dynamic refresh/worker restarts idempotent (no double-send)."""
    __tablename__ = "campaign_recipients"
    __table_args__ = (
        UniqueConstraint("campaign_id", "contact_business_id",
                         name="uq_campaign_recipient_contact"),
        UniqueConstraint("campaign_id", "email",
                         name="uq_campaign_recipient_email"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("email_campaigns.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    email: Mapped[str] = mapped_column(String(320), index=True)  # lowercased snapshot
    name: Mapped[str] = mapped_column(String(240), default="")
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    # pending|sending|sent|delivered|bounced|complained|failed|
    # skipped_suppressed|skipped_status|cancelled
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, index=True)
    variant: Mapped[str] = mapped_column(String(1), default="A")
    email_send_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class EmailSequence(Base):
    __tablename__ = "email_sequences"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft|active|paused|archived
    sending_account_ids: Mapped[str] = mapped_column(Text, default="[]")  # JSON, rotation pool
    window_start_hour: Mapped[int] = mapped_column(Integer, default=9)
    window_end_hour: Mapped[int] = mapped_column(Integer, default=17)
    window_timezone: Mapped[str] = mapped_column(String(64), default="Europe/Budapest")
    window_weekdays: Mapped[str] = mapped_column(Text, default="[0,1,2,3,4]")  # Mon=0
    daily_cap: Mapped[int | None] = mapped_column(Integer, nullable=True)  # sequence-level cap
    stop_on_reply: Mapped[bool] = mapped_column(Boolean, default=True)
    stop_on_bounce: Mapped[bool] = mapped_column(Boolean, default=True)
    stop_on_unsubscribe: Mapped[bool] = mapped_column(Boolean, default=True)
    exclude_customers: Mapped[bool] = mapped_column(Boolean, default=True)
    track_opens: Mapped[bool] = mapped_column(Boolean, default=True)
    track_clicks: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    steps = relationship("SequenceStep", back_populates="sequence", cascade="all, delete-orphan",
                         order_by="SequenceStep.sort_order")

class SequenceStep(Base):
    __tablename__ = "sequence_steps"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    sequence_id: Mapped[str] = mapped_column(ForeignKey("email_sequences.id", ondelete="CASCADE"), index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    delay_days: Mapped[int] = mapped_column(Integer, default=0)
    delay_hours: Mapped[int] = mapped_column(Integer, default=0)
    subject: Mapped[str] = mapped_column(String(500), default="")
    body_html: Mapped[str] = mapped_column(Text, default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    subject_b: Mapped[str | None] = mapped_column(String(500), nullable=True)
    body_html_b: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_text_b: Mapped[str | None] = mapped_column(Text, nullable=True)
    design_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    design_json_b: Mapped[str | None] = mapped_column(Text, nullable=True)
    preheader: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ab_split_percent: Mapped[int] = mapped_column(Integer, default=50)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    sequence = relationship("EmailSequence", back_populates="steps")

class SequenceEnrollment(Base):
    __tablename__ = "sequence_enrollments"
    __table_args__ = (UniqueConstraint("sequence_id", "contact_business_id", name="uq_enrollment_seq_contact"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    sequence_id: Mapped[str] = mapped_column(ForeignKey("email_sequences.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str] = mapped_column(ForeignKey("contact_businesses.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    # active|replied|bounced|unsubscribed|completed|stopped
    current_step_order: Mapped[int] = mapped_column(Integer, default=0)
    next_send_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    stopped_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class EmailSend(Base):
    """Per-recipient send record; dedupe_key makes queue retries idempotent."""
    __tablename__ = "email_sends"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_email_send_dedupe"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("email_campaigns.id", ondelete="SET NULL"), index=True, nullable=True)
    sequence_id: Mapped[str | None] = mapped_column(ForeignKey("email_sequences.id", ondelete="SET NULL"), index=True, nullable=True)
    step_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    enrollment_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    sending_account_id: Mapped[str | None] = mapped_column(ForeignKey("sending_accounts.id", ondelete="SET NULL"), index=True, nullable=True)
    email_identity_id: Mapped[str | None] = mapped_column(ForeignKey("email_identities.id", ondelete="SET NULL"), index=True, nullable=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    to_email: Mapped[str] = mapped_column(String(320), index=True)
    subject: Mapped[str] = mapped_column(String(500), default="")
    variant: Mapped[str] = mapped_column(String(1), default="A")  # A|B
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    # queued|sent|delivered|bounced|complained|failed|skipped_suppressed|skipped_status
    dedupe_key: Mapped[str] = mapped_column(String(200))
    message_id: Mapped[str | None] = mapped_column(String(300), index=True, nullable=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    opened_count: Mapped[int] = mapped_column(Integer, default=0)
    clicked_count: Mapped[int] = mapped_column(Integer, default=0)
    first_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_clicked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    reply_count: Mapped[int] = mapped_column(Integer, default=0)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    bounced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class EmailEvent(Base):
    """Open/click events with link + user-agent derived device/client, for
    campaign reports (top links, device/client)."""
    __tablename__ = "email_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    campaign_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    email_send_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    contact_business_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    event_type: Mapped[str] = mapped_column(String(20), index=True)  # open|click
    url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    device: Mapped[str] = mapped_column(String(30), default="unknown", index=True)
    client: Mapped[str] = mapped_column(String(60), default="unknown", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class EmailJob(Base):
    """DB-backed job queue (worker polls; Redis/ARQ can replace transport later)."""
    __tablename__ = "email_jobs"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_email_job_dedupe"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    job_type: Mapped[str] = mapped_column(String(40), index=True)  # campaign_send|sequence_step
    payload: Mapped[str] = mapped_column(Text, default="{}")  # JSON ids
    dedupe_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending|running|done|failed
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

# ---- Email block editor: media library, brand kit, saved blocks, versions ----
class EmailMedia(Base):
    """Business-scoped email image. File lives under UPLOAD_DATA_DIR/
    email-media/<business_id>/<uuid>.<ext> (generated name, never the
    client filename); served publicly only via HMAC-token URL so email
    clients can fetch it without auth."""
    __tablename__ = "email_media"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(300), default="")
    storage_key: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(60))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    alt_text: Mapped[str] = mapped_column(String(300), default="")
    uploaded_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class BusinessBrandKit(Base):
    """One brand kit per business: logo/colors/fonts/button defaults the
    block editor applies to new designs."""
    __tablename__ = "business_brand_kits"
    __table_args__ = (UniqueConstraint("business_id", name="uq_business_brand_kit_business"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    logo_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    logo_alt: Mapped[str | None] = mapped_column(String(300), nullable=True)
    primary_color: Mapped[str] = mapped_column(String(7), default="#007A38")
    secondary_color: Mapped[str] = mapped_column(String(7), default="#2E2E2E")
    background_color: Mapped[str] = mapped_column(String(7), default="#F7F7F7")
    text_color: Mapped[str] = mapped_column(String(7), default="#2E2E2E")
    link_color: Mapped[str] = mapped_column(String(7), default="#007A38")
    font_family: Mapped[str] = mapped_column(String(40), default="arial")
    button_background: Mapped[str] = mapped_column(String(7), default="#007A38")
    button_color: Mapped[str] = mapped_column(String(7), default="#ffffff")
    button_radius: Mapped[int] = mapped_column(Integer, default=8)
    updated_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class EmailSavedBlock(Base):
    """Reusable saved section/block (design JSON fragment), business-scoped."""
    __tablename__ = "email_saved_blocks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    block_json: Mapped[str] = mapped_column(Text, default="{}")
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class EmailDesignVersion(Base):
    """Capped (20/entity) design history snapshot taken on save."""
    __tablename__ = "email_design_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)  # template|campaign|sequence|footer|signature
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    subject: Mapped[str] = mapped_column(String(500), default="")
    design_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_html: Mapped[str] = mapped_column(Text, default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

# ---- Phase 8: unified inbox + reply sync ----
class Mailbox(Base):
    """IMAP mailbox per business; password Fernet-encrypted, never returned."""
    __tablename__ = "mailboxes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    email_address: Mapped[str] = mapped_column(String(320), index=True)
    imap_host: Mapped[str] = mapped_column(String(240), default="localhost")
    imap_port: Mapped[int] = mapped_column(Integer, default=993)
    imap_username: Mapped[str | None] = mapped_column(String(240), nullable=True)
    password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    use_ssl: Mapped[bool] = mapped_column(Boolean, default=True)
    folder: Mapped[str] = mapped_column(String(120), default="INBOX")
    sending_account_id: Mapped[str | None] = mapped_column(ForeignKey("sending_accounts.id", ondelete="SET NULL"), index=True, nullable=True)
    create_contacts: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    sync_status: Mapped[str] = mapped_column(String(20), default="unknown", index=True)  # unknown|ok|error|disabled
    sync_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_uid: Mapped[int] = mapped_column(Integer, default=0)
    uid_validity: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    # Email connections (0014): per user+business shadow of an identity.
    email_connection_id: Mapped[str | None] = mapped_column(ForeignKey("email_connections.id", ondelete="SET NULL"), index=True, nullable=True)
    email_identity_id: Mapped[str | None] = mapped_column(ForeignKey("email_identities.id", ondelete="SET NULL"), index=True, nullable=True)
    assignment_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    color: Mapped[str | None] = mapped_column(String(20), nullable=True)  # omni inbox badge
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class EmailConnection(Base):
    """Global (all-businesses) email connection: SMTP / SES SMTP / SES API
    transport + optional IMAP, managed by owner/admin only. All secrets
    Fernet-encrypted, write-only via API (has_* booleans only)."""
    __tablename__ = "email_connections"
    __table_args__ = (UniqueConstraint("legacy_source_id", name="uq_email_connection_legacy"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(160))
    provider: Mapped[str] = mapped_column(String(30), default="smtp", index=True)  # smtp|ses_smtp|ses_api
    host: Mapped[str] = mapped_column(String(240), default="localhost")
    port: Mapped[int] = mapped_column(Integer, default=587)
    username: Mapped[str | None] = mapped_column(String(240), nullable=True)
    password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    use_tls: Mapped[bool] = mapped_column(Boolean, default=True)
    use_ssl: Mapped[bool] = mapped_column(Boolean, default=False)
    region: Mapped[str | None] = mapped_column(String(40), nullable=True)
    configuration_set: Mapped[str | None] = mapped_column(String(120), nullable=True)
    access_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    secret_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    imap_host: Mapped[str | None] = mapped_column(String(240), nullable=True)
    imap_port: Mapped[int] = mapped_column(Integer, default=993)
    imap_username: Mapped[str | None] = mapped_column(String(240), nullable=True)
    imap_password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    imap_use_ssl: Mapped[bool] = mapped_column(Boolean, default=True)
    imap_folder: Mapped[str] = mapped_column(String(120), default="INBOX")
    health_status: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    health_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    legacy_source_id: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class EmailIdentity(Base):
    """From-identity on a connection. is_system = the single global identity
    for password reset / invites / system mail; hard-blocked for campaigns."""
    __tablename__ = "email_identities"
    __table_args__ = (UniqueConstraint("legacy_source_id", name="uq_email_identity_legacy"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    connection_id: Mapped[str] = mapped_column(ForeignKey("email_connections.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    from_name: Mapped[str] = mapped_column(String(160), default="")
    from_email: Mapped[str] = mapped_column(String(320), index=True)
    reply_to: Mapped[str | None] = mapped_column(String(320), nullable=True)
    signature: Mapped[str | None] = mapped_column(Text, nullable=True)
    daily_limit: Mapped[int] = mapped_column(Integer, default=50)
    warmup_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    warmup_start_cap: Mapped[int] = mapped_column(Integer, default=10)
    warmup_daily_increment: Mapped[int] = mapped_column(Integer, default=5)
    warmup_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    health_status: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    legacy_source_id: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class EmailIdentityAssignment(Base):
    """Identity -> business (+ optional user) with purpose roles.
    user_id null = business-wide eligible (campaign/transactional), or a
    legacy migrated inbox assignment (is_legacy) visible to inbox members
    until an admin replaces assignments with dedicated user rows."""
    __tablename__ = "email_identity_assignments"
    __table_args__ = (UniqueConstraint("identity_id", "business_id", "user_id",
                                       name="uq_email_assignment_identity_business_user"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    identity_id: Mapped[str] = mapped_column(ForeignKey("email_identities.id", ondelete="CASCADE"), index=True)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    can_campaign: Mapped[bool] = mapped_column(Boolean, default=False)
    can_inbox: Mapped[bool] = mapped_column(Boolean, default=False)
    can_transactional: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default_campaign: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default_inbox: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default_transactional: Mapped[bool] = mapped_column(Boolean, default=False)
    is_legacy: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    mailbox_id: Mapped[str | None] = mapped_column(ForeignKey("mailboxes.id", ondelete="SET NULL"), index=True, nullable=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    campaign_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    sequence_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    enrollment_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    email_send_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    subject: Mapped[str] = mapped_column(String(500), default="")
    normalized_subject: Mapped[str] = mapped_column(String(500), default="", index=True)
    participant_email: Mapped[str | None] = mapped_column(String(320), index=True, nullable=True)
    participant_name: Mapped[str | None] = mapped_column(String(240), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open|archived|snoozed
    classification: Mapped[str] = mapped_column(String(30), default="needs_review", index=True)
    # interested|question|not_interested|auto_reply|other|needs_review
    classification_source: Mapped[str] = mapped_column(String(20), default="heuristic")  # heuristic|manual|ai
    # Omni inbox segmentation (0028): customer_lead|support|billing|
    # newsletter|notification|spam_like; null = not yet segmented.
    category: Mapped[str | None] = mapped_column(String(30), index=True, nullable=True)
    category_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    category_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    category_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # rule|ai|manual
    categorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_classification: Mapped[str | None] = mapped_column(String(30), nullable=True)  # Phase 11
    ai_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0-100, Phase 11
    suggested_reply: Mapped[str | None] = mapped_column(Text, nullable=True)  # Phase 11
    ai_extracted: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON: meeting/objection/etc
    ai_classified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    labels: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of strings
    unread_count: Mapped[int] = mapped_column(Integer, default=0)
    needs_reply: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_starred: Mapped[bool] = mapped_column(Boolean, default=False)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class InboxMessage(Base):
    __tablename__ = "inbox_messages"
    __table_args__ = (UniqueConstraint("business_id", "message_id", name="uq_inbox_message_business_mid"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    mailbox_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    direction: Mapped[str] = mapped_column(String(20), index=True)  # inbound|outbound|internal
    from_email: Mapped[str] = mapped_column(String(320), default="")
    from_name: Mapped[str | None] = mapped_column(String(240), nullable=True)
    to_emails: Mapped[str] = mapped_column(Text, default="[]")  # JSON
    cc_emails: Mapped[str] = mapped_column(Text, default="[]")  # JSON
    subject: Mapped[str] = mapped_column(String(500), default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    body_html: Mapped[str] = mapped_column(Text, default="")  # allowlist-sanitized only
    snippet: Mapped[str] = mapped_column(String(300), default="")
    message_id: Mapped[str | None] = mapped_column(String(300), index=True, nullable=True)
    in_reply_to: Mapped[str | None] = mapped_column(String(300), index=True, nullable=True)
    references: Mapped[str] = mapped_column(Text, default="[]")  # JSON message-ids
    headers: Mapped[str] = mapped_column(Text, default="{}")  # JSON subset, untrusted
    attachments: Mapped[str] = mapped_column(Text, default="[]")  # JSON metadata only
    classification: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_auto_reply: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="received", index=True)
    # received|sent|scheduled|failed|note
    email_send_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    sending_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    author_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    notification_type: Mapped[str] = mapped_column(String(40), index=True)  # new_reply|...
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(String(500), nullable=True)
    entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    link_url: Mapped[str | None] = mapped_column(String(500), nullable=True)  # Phase 13 deep link
    dedupe_key: Mapped[str | None] = mapped_column(String(240), unique=True, index=True, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class ConversationUserState(Base):
    """Per-user read state on (shared) conversations: unread for a user =
    inbound messages after last_read_at. No row = legacy global count."""
    __tablename__ = "conversation_user_states"
    __table_args__ = (UniqueConstraint("conversation_id", "user_id",
                                       name="uq_conv_user_state"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # False = row exists only for the star; unread falls back to the
    # legacy global count until the user actually reads/marks unread.
    read_tracked: Mapped[bool] = mapped_column(Boolean, default=True)
    # Per-user star/important (0029): my star on a shared mailbox is mine
    # only. conversations.is_starred is legacy/global, no longer read.
    is_starred: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    starred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class InboxSenderRule(Base):
    """Manual category correction -> future mail from this sender in this
    business gets the category by rule."""
    __tablename__ = "inbox_sender_rules"
    __table_args__ = (UniqueConstraint("business_id", "sender_email",
                                       name="uq_inbox_sender_rule"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    sender_email: Mapped[str] = mapped_column(String(320), index=True)
    category: Mapped[str] = mapped_column(String(30))
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class InboxSettings(Base):
    """Per-business omni inbox segmentation settings."""
    __tablename__ = "inbox_settings"
    __table_args__ = (UniqueConstraint("business_id", name="uq_inbox_settings_business"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    notify_categories: Mapped[str] = mapped_column(Text, default='["customer_lead", "support"]')
    auto_archive_newsletters_days: Mapped[int | None] = mapped_column(Integer, nullable=True)  # null=off, 0=immediate
    ai_segmentation: Mapped[bool] = mapped_column(Boolean, default=True)
    # Auto-star rules (0029): JSON lists; matching inbound mail is starred
    # for every user with access to the mailbox.
    auto_star_categories: Mapped[str] = mapped_column(Text, default="[]")
    auto_star_senders: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

# ---- Phase 9: automations ----
class Automation(Base):
    __tablename__ = "automations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft|active|paused
    trigger_type: Mapped[str] = mapped_column(String(60), index=True)
    trigger_config: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    conditions: Mapped[str] = mapped_column(Text, default="{}")  # JSON {match, conditions[]}
    steps: Mapped[str] = mapped_column(Text, default="[]")  # JSON ordered steps (branch nests)
    reentry_policy: Mapped[str] = mapped_column(String(20), default="always")  # once|always|cooldown
    cooldown_days: Mapped[int] = mapped_column(Integer, default=30)
    webhook_secret_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    template_key: Mapped[str | None] = mapped_column(String(80), index=True, nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class AutomationEnrollment(Base):
    __tablename__ = "automation_enrollments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    automation_id: Mapped[str] = mapped_column(ForeignKey("automations.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|waiting|completed|failed|stopped
    current_step_index: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    context: Mapped[str] = mapped_column(Text, default="{}")  # JSON ids/payload/queue
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class AutomationRun(Base):
    __tablename__ = "automation_runs"
    __table_args__ = (UniqueConstraint("automation_id", "event_key", name="uq_automation_run_event"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    automation_id: Mapped[str] = mapped_column(ForeignKey("automations.id", ondelete="CASCADE"), index=True)
    enrollment_id: Mapped[str | None] = mapped_column(ForeignKey("automation_enrollments.id", ondelete="SET NULL"), index=True, nullable=True)
    contact_business_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    trigger_type: Mapped[str] = mapped_column(String(60), index=True)
    event_key: Mapped[str] = mapped_column(String(240), index=True)
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)
    # running|waiting|completed|failed|skipped|dry_run
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    context: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class AutomationStepLog(Base):
    __tablename__ = "automation_step_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("automation_runs.id", ondelete="CASCADE"), index=True)
    automation_id: Mapped[str] = mapped_column(String(36), index=True)
    step_index: Mapped[int] = mapped_column(Integer, default=0)
    step_type: Mapped[str] = mapped_column(String(60), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)  # completed|failed|skipped|waiting|would_do
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

# ---- Phase 10: projects & tasks ----
class ProjectTemplate(Base):
    __tablename__ = "project_templates"
    __table_args__ = (UniqueConstraint("business_id", "template_key", name="uq_project_template_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    template_key: Mapped[str] = mapped_column(String(80), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    stages: Mapped[str] = mapped_column(Text, default="[]")  # JSON [{name,color,is_done}]
    tasks: Mapped[str] = mapped_column(Text, default="[]")  # JSON task templates w/ offsets
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    subscription_id: Mapped[str | None] = mapped_column(ForeignKey("subscriptions.id", ondelete="SET NULL"), index=True, nullable=True)
    template_id: Mapped[str | None] = mapped_column(ForeignKey("project_templates.id", ondelete="SET NULL"), index=True, nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(240), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="planned", index=True)  # planned|active|on_hold|done|archived
    color: Mapped[str] = mapped_column(String(7), default="#00B14F")
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    budget_minutes: Mapped[int] = mapped_column(Integer, default=0)
    budget_amount_minor: Mapped[int] = mapped_column(Integer, default=0)
    hourly_rate_minor: Mapped[int] = mapped_column(Integer, default=0)  # billable
    cost_rate_minor: Mapped[int] = mapped_column(Integer, default=0)  # internal cost
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class ProjectMember(Base):
    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    role: Mapped[str] = mapped_column(String(30), default="member")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class ProjectStage(Base):
    __tablename__ = "project_stages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    color: Mapped[str] = mapped_column(String(7), default="#9CA3AF")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True, nullable=True)
    stage_id: Mapped[str | None] = mapped_column(ForeignKey("project_stages.id", ondelete="SET NULL"), index=True, nullable=True)
    parent_task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True, nullable=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id", ondelete="SET NULL"), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(300), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open|in_progress|done|cancelled
    priority: Mapped[str] = mapped_column(String(20), default="normal", index=True)  # low|normal|high|urgent
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    estimate_minutes: Mapped[int] = mapped_column(Integer, default=0)
    labels: Mapped[str] = mapped_column(Text, default="[]")  # JSON list[str]
    custom_fields: Mapped[str] = mapped_column(Text, default="{}")  # JSON object, validated
    recurring_rule: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON {freq,interval}
    recurrence_parent_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    overdue_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class TaskAssignee(Base):
    __tablename__ = "task_assignees"
    __table_args__ = (UniqueConstraint("task_id", "user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class TaskDependency(Base):
    """task_id is blocked by blocked_by_task_id."""
    __tablename__ = "task_dependencies"
    __table_args__ = (UniqueConstraint("task_id", "blocked_by_task_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    blocked_by_task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class TaskChecklistItem(Base):
    __tablename__ = "task_checklist_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    is_done: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class TaskComment(Base):
    __tablename__ = "task_comments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    author_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    mentioned_user_ids: Mapped[str] = mapped_column(Text, default="[]")  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class TaskAttachment(Base):
    __tablename__ = "task_attachments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(160), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    storage_key: Mapped[str] = mapped_column(String(300), unique=True)  # generated, never user path
    uploaded_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class TimeEntry(Base):
    __tablename__ = "time_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), index=True, nullable=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True, nullable=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # null = running timer
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0)
    billable: Mapped[bool] = mapped_column(Boolean, default=True)
    hourly_rate_minor: Mapped[int] = mapped_column(Integer, default=0)  # billable snapshot
    cost_rate_minor: Mapped[int] = mapped_column(Integer, default=0)  # internal cost snapshot
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)  # timer|manual
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---- Phase 11: AI via OpenRouter ----
class AiBusinessSettings(Base):
    __tablename__ = "ai_business_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    monthly_budget_microusd: Mapped[int] = mapped_column(Integer, default=20000000)  # $20.00
    auto_classify: Mapped[bool] = mapped_column(Boolean, default=True)
    suggested_replies: Mapped[bool] = mapped_column(Boolean, default=True)
    model_overrides: Mapped[str] = mapped_column(Text, default="{}")  # JSON task->model (non-secret, legacy)
    # JSON task->{model,fallback_model,temperature,max_tokens,enabled}
    task_configs: Mapped[str] = mapped_column(Text, default="{}")
    # Null = inherit global budget_alert_percent.
    budget_alert_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Optional per-business override of the global fallback model.
    fallback_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class AiGlobalSettings(Base):
    """Singleton (singleton_key='global') LLM defaults for all businesses.
    Holds no secrets: the OpenRouter key stays in backend env only."""
    __tablename__ = "ai_global_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    singleton_key: Mapped[str] = mapped_column(String(20), unique=True, default="global")
    default_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    # Global fallback: tried after primary + per-task fallback on
    # provider/rate/timeout/model/invalid-output failure (never auth/budget).
    fallback_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    task_configs: Mapped[str] = mapped_column(Text, default="{}")  # JSON, see AiBusinessSettings
    budget_alert_percent: Mapped[int] = mapped_column(Integer, default=80)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class AiUsageLog(Base):
    """Usage/cost only - never prompt content or secrets."""
    __tablename__ = "ai_usage_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    task: Mapped[str] = mapped_column(String(40), index=True)
    model: Mapped[str] = mapped_column(String(160))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_microusd: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ok", index=True)  # ok|error|invalid_output|blocked
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Set on the row that answered via fallback: which model failed first
    # in the chain step before it, and why (provider_429, timeout, ...).
    fallback_from: Mapped[str | None] = mapped_column(String(160), nullable=True)
    fallback_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class AiCache(Base):
    __tablename__ = "ai_cache"
    __table_args__ = (UniqueConstraint("business_id", "cache_key", name="uq_ai_cache_business_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    cache_key: Mapped[str] = mapped_column(String(200), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")  # JSON structured result + source numbers
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

# ---- Phase 12: per-business API keys, idempotency, outgoing webhooks ----
class ApiKey(Base):
    """Per-business API key. Only SHA-256 hash + display prefix stored; the
    full key is shown once at create/rotate. Key determines business scope."""
    __tablename__ = "api_keys"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    prefix: Mapped[str] = mapped_column(String(40), index=True)  # e.g. crm_live_ab12cd34
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    scopes: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    ip_allowlist: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of IP/CIDR
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, default=300)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class ApiIdempotencyRecord(Base):
    """Stored response for Idempotency-Key replays on public API writes."""
    __tablename__ = "api_idempotency_records"
    __table_args__ = (UniqueConstraint("business_id", "api_key_id", "idempotency_key",
                                       "method", "path", name="uq_api_idempotency"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    api_key_id: Mapped[str] = mapped_column(ForeignKey("api_keys.id", ondelete="CASCADE"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), index=True)
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(500))
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class WebhookSubscription(Base):
    """Outgoing webhook endpoint per business. Secret Fernet-encrypted (needed
    to sign deliveries), shown once at create/rotate, never returned again."""
    __tablename__ = "webhook_subscriptions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    url: Mapped[str] = mapped_column(String(1000))
    events: Mapped[str] = mapped_column(Text, default="[]")  # JSON list, ["*"] = all
    secret_encrypted: Mapped[str] = mapped_column(Text)
    secret_prefix: Mapped[str] = mapped_column(String(40), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disabled_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class WebhookDelivery(Base):
    """One delivery attempt series per (subscription, event); worker retries
    with backoff. Payload is the exact signed envelope JSON."""
    __tablename__ = "webhook_deliveries"
    __table_args__ = (UniqueConstraint("subscription_id", "event_id", name="uq_webhook_delivery_event"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    subscription_id: Mapped[str] = mapped_column(ForeignKey("webhook_subscriptions.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    event_id: Mapped[str] = mapped_column(String(300), index=True)
    payload: Mapped[str] = mapped_column(Text)  # JSON envelope
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending|succeeded|failed|dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    last_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


# ---- Phase 13: PWA push, preferences, calendar booking ----
class PushSubscription(Base):
    """Web-push endpoint per user/device. Keys are the browser subscription
    keys (not secrets we mint); endpoint is unique so re-subscribing upserts."""
    __tablename__ = "push_subscriptions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True, index=True)
    p256dh: Mapped[str] = mapped_column(Text)
    auth_key: Mapped[str] = mapped_column(Text)
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class NotificationPreference(Base):
    __tablename__ = "notification_preferences"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    push_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    replies: Mapped[bool] = mapped_column(Boolean, default=True)
    tasks_due: Mapped[bool] = mapped_column(Boolean, default=True)
    payment_failed: Mapped[bool] = mapped_column(Boolean, default=True)
    trial_ending: Mapped[bool] = mapped_column(Boolean, default=True)
    mentions: Mapped[bool] = mapped_column(Boolean, default=True)
    email_digest: Mapped[str] = mapped_column(String(20), default="off")  # off|daily|weekly (stored; sender later)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class BookingPage(Base):
    """Public booking link per business/owner. Availability JSON:
    [{weekday:0=Mon..6, start:"09:00", end:"17:00"}] in page timezone."""
    __tablename__ = "booking_pages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=30)
    buffer_minutes: Mapped[int] = mapped_column(Integer, default=0)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Budapest")
    availability: Mapped[str] = mapped_column(Text, default="[]")  # JSON windows
    pipeline_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    stage_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    create_deal: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    booking_page_id: Mapped[str] = mapped_column(ForeignKey("booking_pages.id", ondelete="CASCADE"), index=True)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(ForeignKey("contact_businesses.id", ondelete="SET NULL"), index=True, nullable=True)
    deal_id: Mapped[str | None] = mapped_column(ForeignKey("deals.id", ondelete="SET NULL"), index=True, nullable=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), index=True, nullable=True)
    invitee_name: Mapped[str] = mapped_column(String(200))
    invitee_email: Mapped[str] = mapped_column(String(320), index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Budapest")
    status: Mapped[str] = mapped_column(String(20), default="booked", index=True)  # booked|cancelled
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    manage_token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # cancel/reschedule link
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

# ---- Admin system logs (migration 0016) ----
# Diagnostic error/warning store for owner/admin. Deliberately separate
# from AuditLog (who-did-what): system logs are deduped by fingerprint,
# retention-pruned, and deletable; audit rows are none of those.
# user_id/business_id are plain strings (no FK) so logs survive user/
# business deletion and can be written sessionlessly during failures.
class SystemLog(Base):
    __tablename__ = "system_logs"
    __table_args__ = (
        CheckConstraint("level IN ('error','warning','critical')",
                        name="ck_system_logs_level"),
        CheckConstraint(
            "source IN ('api','worker','email','imap','automation','ai','system')",
            name="ck_system_logs_source"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    level: Mapped[str] = mapped_column(String(20), index=True)  # error|warning|critical
    source: Mapped[str] = mapped_column(String(20), index=True)
    message: Mapped[str] = mapped_column(Text)
    exception_type: Mapped[str | None] = mapped_column(String(200), nullable=True)
    stack_trace: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    business_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    context: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class SystemLogSettings(Base):
    """Singleton (id=1): warning capture toggle + retention limits."""
    __tablename__ = "system_log_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_system_log_settings_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    capture_warnings: Mapped[bool] = mapped_column(Boolean, default=True)
    retention_days: Mapped[int] = mapped_column(Integer, default=90)
    max_rows: Mapped[int] = mapped_column(Integer, default=10000)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


# ---- CSV import jobs (migration 0018, 20k scalability) ----
class ImportJob(Base):
    """Background CSV contact import: uploaded file is stored under
    UPLOAD_DATA_DIR/imports, parsed streaming in chunks by
    app.import_service (BackgroundTasks + worker pickup), progress and
    per-row errors recorded here for UI polling. No row cap."""
    __tablename__ = "import_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    kind: Mapped[str] = mapped_column(String(30), default="contacts_csv")
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)  # queued|running|done|failed
    file_path: Mapped[str] = mapped_column(String(500))
    options: Mapped[str] = mapped_column(Text, default="{}")  # JSON {mapping,duplicate,tag_ids,list_ids,preset}
    total_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    processed_rows: Mapped[int] = mapped_column(Integer, default=0)
    created_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[str] = mapped_column(Text, default="[]")  # JSON list[str], capped
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)



# ---- MCP P0 + in-CRM chatbot (migration 0022) ----
class McpSettings(Base):
    """Singleton (singleton_key='global') master/channel switches.
    Master defaults OFF (safe rollout, docs/MCP.md section 7.2); the
    external/chatbot channel switches default on so enabling the master
    switch is the single deliberate act. No secrets stored here."""
    __tablename__ = "mcp_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    singleton_key: Mapped[str] = mapped_column(String(20), unique=True, default="global")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)  # master
    external_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    chatbot_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class McpBusinessSettings(Base):
    """Per-business channel overrides; null = inherit global channel switch."""
    __tablename__ = "mcp_business_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), unique=True, index=True)
    external_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    chatbot_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class McpToolSetting(Base):
    """Toggle/tier row for one tool OR one group, global (business_id null)
    or per-business override. enabled/approval_tier null = inherit.
    scope_key enforces uniqueness despite nullable columns."""
    __tablename__ = "mcp_tool_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    scope_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    tool_name: Mapped[str | None] = mapped_column(String(120), index=True, nullable=True)
    group_name: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    business_id: Mapped[str | None] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True, nullable=True)
    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    approval_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)  # auto|confirm|admin-only
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class McpCallLog(Base):
    """One row per tool call from either surface (external MCP or chatbot),
    including disabled/rate-limited rejections. Args are redacted summary
    JSON only - never raw bodies/secrets."""
    __tablename__ = "mcp_call_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    source: Mapped[str] = mapped_column(String(20), index=True)  # mcp_external|chatbot
    tool_name: Mapped[str] = mapped_column(String(120), index=True)
    group_name: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    business_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    api_key_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    error_code: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    approval_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    args_summary: Mapped[str] = mapped_column(Text, default="{}")  # redacted JSON
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

class ChatConversation(Base):
    """In-CRM chatbot conversation, owned by one user in one business."""
    __tablename__ = "chat_conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(30), default="active")  # active|pending_confirmation
    pending_confirmation: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)

class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("chat_conversations.id", ondelete="CASCADE"), index=True)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    role: Mapped[str] = mapped_column(String(20), index=True)  # user|assistant|tool|system
    content: Mapped[str] = mapped_column(Text, default="")
    tool_calls: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    tool_call_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_microusd: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


# ---- Composite indexes for hot business-scoped filters (migration 0018) ----
# Declared here so create_all (tests/load test) matches migrated Postgres.
# Keep in sync with alembic 0018; Postgres-only pg_trgm GIN indexes live
# only in the migration (guarded by dialect).
def _ix(name, table, *cols):
    return Index(name, *[table.c[c] for c in cols])

COMPOSITE_INDEXES = [
    _ix("ix_cb_business_deleted_created", ContactBusiness.__table__, "business_id", "deleted_at", "created_at"),
    _ix("ix_cb_business_lifecycle_deleted", ContactBusiness.__table__, "business_id", "lifecycle_stage", "deleted_at"),
    _ix("ix_cb_business_email_status_deleted", ContactBusiness.__table__, "business_id", "email_status", "deleted_at"),
    _ix("ix_cb_business_owner_deleted", ContactBusiness.__table__, "business_id", "owner_user_id", "deleted_at"),
    _ix("ix_cb_business_company_deleted", ContactBusiness.__table__, "business_id", "company_id", "deleted_at"),
    _ix("ix_companies_business_deleted_name", Company.__table__, "business_id", "deleted_at", "name"),
    _ix("ix_contact_tags_business_tag_cb", ContactTag.__table__, "business_id", "tag_id", "contact_business_id"),
    _ix("ix_contact_list_members_business_list_cb", ContactListMember.__table__, "business_id", "list_id", "contact_business_id"),
    _ix("ix_deals_business_pipeline_stage_created", Deal.__table__, "business_id", "pipeline_id", "stage_id", "deleted_at", "created_at"),
    _ix("ix_deals_business_status_next_action", Deal.__table__, "business_id", "status", "deleted_at", "next_action_date"),
    _ix("ix_deals_business_owner_status", Deal.__table__, "business_id", "owner_user_id", "status", "deleted_at"),
    _ix("ix_deals_business_contact_deleted", Deal.__table__, "business_id", "contact_business_id", "deleted_at"),
    _ix("ix_deal_history_business_pipeline_stage_created", DealStageHistory.__table__, "business_id", "pipeline_id", "to_stage_id", "created_at"),
    _ix("ix_deal_history_deal_created", DealStageHistory.__table__, "deal_id", "created_at"),
    _ix("ix_deal_exits_business_created_type", DealExit.__table__, "business_id", "created_at", "exit_type"),
    _ix("ix_conversations_business_status_last", Conversation.__table__, "business_id", "status", "deleted_at", "last_message_at"),
    _ix("ix_conversations_business_class_last", Conversation.__table__, "business_id", "classification", "last_message_at"),
    _ix("ix_conversations_business_assigned_last", Conversation.__table__, "business_id", "assigned_user_id", "last_message_at"),
    _ix("ix_conversations_business_needs_reply_last", Conversation.__table__, "business_id", "needs_reply", "last_message_at"),
    _ix("ix_inbox_messages_conv_direction_created", InboxMessage.__table__, "conversation_id", "direction", "created_at"),
    _ix("ix_email_sends_business_status_sent", EmailSend.__table__, "business_id", "status", "sent_at"),
    _ix("ix_email_sends_campaign_status", EmailSend.__table__, "campaign_id", "status"),
    _ix("ix_timeline_business_contact_created", TimelineEvent.__table__, "business_id", "contact_business_id", "created_at"),
    _ix("ix_timeline_business_created", TimelineEvent.__table__, "business_id", "created_at"),
    _ix("ix_payments_business_status_paid", Payment.__table__, "business_id", "status", "deleted_at", "paid_at"),
    _ix("ix_expenses_business_status_date", Expense.__table__, "business_id", "status", "deleted_at", "expense_date"),
    _ix("ix_subscriptions_business_status_deleted", Subscription.__table__, "business_id", "status", "deleted_at"),
    _ix("ix_invoices_business_status_deleted", Invoice.__table__, "business_id", "status", "deleted_at"),
    _ix("ix_suppressions_business_email", Suppression.__table__, "business_id", "email"),
    _ix("ix_automations_business_status_trigger", Automation.__table__, "business_id", "status", "trigger_type", "deleted_at"),
    _ix("ix_automation_enrollments_business_status_due", AutomationEnrollment.__table__, "business_id", "status", "due_at"),
    _ix("ix_email_jobs_status_run_at", EmailJob.__table__, "status", "run_at"),
    _ix("ix_import_jobs_business_status_created", ImportJob.__table__, "business_id", "status", "created_at"),
    _ix("ix_tasks_business_status_due", Task.__table__, "business_id", "status", "deleted_at", "due_at"),
    _ix("ix_campaign_recipients_campaign_status_sched", CampaignRecipient.__table__, "campaign_id", "status", "scheduled_for"),
    _ix("ix_campaign_recipients_business_status_sched", CampaignRecipient.__table__, "business_id", "status", "scheduled_for"),
    _ix("ix_email_events_campaign_type_created", EmailEvent.__table__, "campaign_id", "event_type", "created_at"),
]

class McpIdempotencyRecord(Base):
    """Stored response for MCP/chatbot write-tool idempotency keys
    (docs/MCP.md section 2.5, migration 0023). Scoped to credential +
    tool + business; same key + different payload = 409 conflict.
    Response body is the tool result JSON (same policy as the public
    API idempotency table)."""
    __tablename__ = "mcp_idempotency_records"
    __table_args__ = (UniqueConstraint(
        "credential_key", "tool_name", "idempotency_key",
        name="uq_mcp_idempotency"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    credential_key: Mapped[str] = mapped_column(String(120), index=True)
    tool_name: Mapped[str] = mapped_column(String(120), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), index=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    response_body: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

# ---- Smart Links (migration 0025): FluentCRM-style reusable links ----
class SmartLink(Base):
    """Per-business reusable link served at /s/<slug>. The destination only
    ever comes from this row (never a query param), so the public endpoint
    cannot be turned into an open redirect. Slug is unique per business;
    the signed click token carries business+link ids, which is what
    disambiguates the same slug existing in two businesses. Actions is a
    JSON list of {"type": ..., "config": {...}} executed per identified
    contact on a human click (see app/smart_link_service.py). Soft delete
    keeps click history/stats; a deleted slug stays reserved."""
    __tablename__ = "smart_links"
    __table_args__ = (UniqueConstraint("business_id", "slug",
                                       name="uq_smart_link_business_slug"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(120), index=True)
    destination_url: Mapped[str] = mapped_column(Text)
    actions: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, onupdate=now)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

class SmartLinkClick(Base):
    """One row per public click (human, bot/scanner, and invalid-token
    clicks that still redirected). actions_executed is the JSON action log
    ([{type, status, detail|error, dedupe_key}]) and doubles as the
    dedupe record for once-per-contact actions. IP is stored only as an
    HMAC hash, never raw."""
    __tablename__ = "smart_link_clicks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    business_id: Mapped[str] = mapped_column(String(36), index=True)
    smart_link_id: Mapped[str] = mapped_column(
        ForeignKey("smart_links.id", ondelete="CASCADE"), index=True)
    contact_business_id: Mapped[str | None] = mapped_column(
        ForeignKey("contact_businesses.id", ondelete="SET NULL"),
        index=True, nullable=True)
    contact_id: Mapped[str | None] = mapped_column(
        String(36), index=True, nullable=True)
    source_type: Mapped[str | None] = mapped_column(
        String(30), index=True, nullable=True)
    # campaign|sequence|automation|template|manual|...
    source_id: Mapped[str | None] = mapped_column(
        String(36), index=True, nullable=True)
    email_send_id: Mapped[str | None] = mapped_column(
        String(36), index=True, nullable=True)
    clicked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, index=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    device: Mapped[str] = mapped_column(String(30), default="unknown")
    client: Mapped[str] = mapped_column(String(60), default="unknown")
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    bot_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    token_valid: Mapped[bool] = mapped_column(Boolean, default=False)
    actions_executed: Mapped[str] = mapped_column(Text, default="[]")  # JSON
    dedupe_key: Mapped[str | None] = mapped_column(
        String(240), index=True, nullable=True)
    deduped: Mapped[bool] = mapped_column(Boolean, default=False)
