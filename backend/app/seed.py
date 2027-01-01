"""Seed owner + 3 businesses. Usage: python -m app.seed (env SEED_OWNER_*)."""
import re
from .config import get_settings
from .db import Base, SessionLocal, engine
from .models import Business, Membership, User
from .security import hash_password

def main():
    Base.metadata.create_all(engine)
    s = get_settings(); db = SessionLocal()
    user = db.query(User).filter_by(email=s.seed_owner_email.lower()).first()
    if not user:
        user = User(name=s.seed_owner_name, email=s.seed_owner_email.lower(), password_hash=hash_password(s.seed_owner_password))
        db.add(user); db.flush(); print(f"created owner {user.email}")
    for name in ["Khutbif AI", "Sellwithmi", "Agency Services"]:
        slug = re.sub(r"[^a-z0-9]+","-",name.lower()).strip("-")
        b = db.query(Business).filter_by(slug=slug).first()
        if not b:
            b = Business(name=name, slug=slug); db.add(b); db.flush(); print(f"created business {name}")
        if not db.query(Membership).filter_by(user_id=user.id, business_id=b.id).first():
            db.add(Membership(user_id=user.id, business_id=b.id, role="owner"))
        # Default finance categories are defaults, not sample data.
        from .finance_ledger import ensure_default_categories
        ensure_default_categories(db, b.id)
    db.commit(); print("seed complete")
    seed_samples(db, user)
    seed_phase4(db, user)
    seed_phase5(db, user)
    seed_phase7(db, user)
    seed_phase8(db, user)
    seed_phase9(db, user)
    seed_phase10(db, user)


def seed_samples(db, owner):
    """Labeled sample contacts/companies/tags so UI can be evaluated. Idempotent."""
    import json as _json
    from .models import (Company, Contact, ContactBusiness, ContactList, ContactListMember,
                         ContactTag, CustomField, LeadForm, Segment, Tag)
    def biz(slug): return db.query(Business).filter_by(slug=slug).first()
    kh, sw = biz("khutbif-ai"), biz("sellwithmi")
    if not kh or not sw: return
    def get_or_create(model, defaults=None, **kw):
        row = db.query(model).filter_by(**kw).first()
        if not row:
            row = model(**kw, **(defaults or {})); db.add(row); db.flush()
        return row
    mosque_tag = get_or_create(Tag, {"color": "#00B14F"}, business_id=kh.id, name="Mosque")
    trial_tag = get_or_create(Tag, {}, business_id=kh.id, name="Trial")
    store_tag = get_or_create(Tag, {}, business_id=sw.id, name="Webshop")
    outreach = get_or_create(ContactList, {"description": "Sample cold outreach list"}, business_id=kh.id, name="Mosque Outreach")
    get_or_create(CustomField, {"label": "Congregation size", "field_type": "number"}, business_id=kh.id, key="congregation_size")
    get_or_create(CustomField, {"label": "Khutbah language", "field_type": "dropdown", "options": _json.dumps(["Arabic","Urdu","Turkish","English","Other"])}, business_id=kh.id, key="khutbah_language")
    get_or_create(CustomField, {"label": "Has display/TV", "field_type": "checkbox"}, business_id=kh.id, key="has_display")
    alnoor = get_or_create(Company, {"domain": "al-noor-mosque.example", "industry": "Mosque", "country": "Germany", "city": "Berlin", "owner_user_id": owner.id}, business_id=kh.id, name="Al-Noor Mosque (sample)")
    bilal = get_or_create(Company, {"domain": "bilal-centre.example", "industry": "Mosque", "country": "United Kingdom", "city": "London", "owner_user_id": owner.id}, business_id=kh.id, name="Bilal Centre (sample)")
    shop = get_or_create(Company, {"domain": "sample-store.example", "industry": "E-commerce", "country": "Hungary", "city": "Budapest", "owner_user_id": owner.id}, business_id=sw.id, name="Sample Store Kft. (sample)")
    samples = [
        (kh, alnoor, "Ahmed", "Khan", "ahmed.sample@al-noor-mosque.example", "Chair", "customer", 86, [mosque_tag], [outreach]),
        (kh, bilal, "Yusuf", "Ali", "yusuf.sample@bilal-centre.example", "Director", "opportunity", 72, [mosque_tag, trial_tag], [outreach]),
        (sw, shop, "Sara", "Nagy", "sara.sample@sample-store.example", "Owner", "lead", 55, [store_tag], []),
    ]
    for business, company, first, last, email, role, lifecycle, score, tags, lists in samples:
        person = db.query(Contact).filter_by(email=email).first()
        if not person:
            person = Contact(first_name=first, last_name=last, email=email, city=company.city, country=company.country)
            db.add(person); db.flush()
        cb = db.query(ContactBusiness).filter_by(business_id=business.id, contact_id=person.id).first()
        if not cb:
            cb = ContactBusiness(business_id=business.id, contact_id=person.id, company_id=company.id,
                                 company_role=role, lifecycle_stage=lifecycle, lead_score=score,
                                 owner_user_id=owner.id, source="sample_seed")
            db.add(cb); db.flush()
            for t in tags: db.add(ContactTag(business_id=business.id, contact_business_id=cb.id, tag_id=t.id))
            for l in lists: db.add(ContactListMember(business_id=business.id, contact_business_id=cb.id, list_id=l.id))
    get_or_create(Segment, {"rules": _json.dumps({"match": "all", "conditions": [{"field": "lifecycle_stage", "op": "eq", "value": "customer"}]})},
                  business_id=kh.id, name="Customers (sample)")
    if not db.query(LeadForm).filter_by(slug="khutbif-demo-request").first():
        db.add(LeadForm(business_id=kh.id, name="Khutbif demo request", slug="khutbif-demo-request",
                        fields=_json.dumps(["first_name","last_name","email","phone","company_name"]),
                        tag_ids=_json.dumps([mosque_tag.id]), list_ids=_json.dumps([outreach.id])))
    db.commit(); print("sample contacts seeded")

def seed_phase4(db, owner):
    """Products, pipelines, exit reasons, sample deals (labeled). Idempotent."""
    from datetime import datetime, timedelta, timezone
    from .models import (Company, ContactBusiness, Deal, DealLineItem, DealStageHistory,
                         ExitReason, Pipeline, PipelineStage, Product)
    from .routers.deals import DEFAULT_EXIT_REASONS
    def biz(slug): return db.query(Business).filter_by(slug=slug).first()
    kh, sw, ag = biz("khutbif-ai"), biz("sellwithmi"), biz("agency-services")
    if not (kh and sw and ag): return
    def product(business, name, **kw):
        row = db.query(Product).filter_by(business_id=business.id, name=name).first()
        if not row:
            row = Product(business_id=business.id, name=name, **kw); db.add(row); db.flush()
        return row
    def pipeline(business, name, stages, default=False):
        row = db.query(Pipeline).filter_by(business_id=business.id, name=name).first()
        if not row:
            row = Pipeline(business_id=business.id, name=name, is_default=default)
            db.add(row); db.flush()
            for idx, (sname, color, prob, won, lost) in enumerate(stages):
                db.add(PipelineStage(business_id=business.id, pipeline_id=row.id, name=sname,
                                     color=color, sort_order=idx, probability=prob,
                                     is_won=won, is_lost=lost, stale_after_days=14))
            db.flush()
        return row
    outreach_stages = [("New Lead","#9CA3AF",10,False,False),("Contacted","#3B82F6",20,False,False),
        ("Replied","#06B6D4",35,False,False),("Interested","#F59E0B",50,False,False),
        ("Demo Booked","#8B5CF6",65,False,False),("Trial","#14B8A6",80,False,False),
        ("Proposal Sent","#6366F1",85,False,False),("Negotiation","#EC4899",90,False,False),
        ("Won","#00B14F",100,True,False),("Lost","#DC2626",0,False,True)]
    sales_stages = [("New Lead","#9CA3AF",10,False,False),("Contacted","#3B82F6",25,False,False),
        ("Demo Booked","#8B5CF6",55,False,False),("Trial","#14B8A6",75,False,False),
        ("Proposal Sent","#6366F1",85,False,False),("Won","#00B14F",100,True,False),
        ("Lost","#DC2626",0,False,True)]
    kh_pipe = pipeline(kh, "Mosque Outreach", outreach_stages, default=True)
    pipeline(kh, "Inbound Trials", sales_stages)
    sw_pipe = pipeline(sw, "Sellwithmi Sales", sales_stages, default=True)
    ag_pipe = pipeline(ag, "New Clients", [("New Lead","#9CA3AF",10,False,False),
        ("Discovery","#3B82F6",30,False,False),("Proposal Sent","#6366F1",60,False,False),
        ("Negotiation","#EC4899",85,False,False),("Won","#00B14F",100,True,False),
        ("Lost","#DC2626",0,False,True)], default=True)
    pipeline(ag, "Upsells", sales_stages)
    for business in (kh, sw, ag):
        for idx, (name, cat) in enumerate(DEFAULT_EXIT_REASONS):
            if not db.query(ExitReason).filter_by(business_id=business.id, name=name).first():
                db.add(ExitReason(business_id=business.id, name=name, category=cat, sort_order=idx))
    product(kh, "Free", product_type="saas_plan", pricing_model="monthly", price_minor=0, sort_order=0)
    product(kh, "ILM", product_type="saas_plan", pricing_model="monthly", price_minor=3000, setup_fee_minor=9900, trial_days=14, sort_order=1)
    majlis = product(kh, "Majlis", product_type="saas_plan", pricing_model="monthly", price_minor=4000, setup_fee_minor=9900, trial_days=14, sort_order=2)
    ummah = product(kh, "Ummah", product_type="saas_plan", pricing_model="monthly", price_minor=5000, setup_fee_minor=9900, trial_days=14, sort_order=3)
    starter = product(sw, "Starter (sample)", product_type="saas_plan", pricing_model="monthly", price_minor=2900, trial_days=14, sort_order=0)
    product(sw, "Growth (sample)", product_type="saas_plan", pricing_model="monthly", price_minor=7900, trial_days=14, sort_order=1)
    product(ag, "Website build (sample)", product_type="service", pricing_model="one_time", price_minor=250000, sort_order=0)
    product(ag, "Care retainer (sample)", product_type="retainer", pricing_model="monthly", price_minor=50000, sort_order=1)
    db.commit()
    # Sample deals tied to Phase 3 sample contacts.
    def stage(pipe, name):
        return db.query(PipelineStage).filter_by(pipeline_id=pipe.id, name=name).first()
    def sample_deal(business, pipe, stage_name, company_name, prod, title, next_action):
        if db.query(Deal).filter_by(business_id=business.id, title=title).first(): return
        company = db.query(Company).filter_by(business_id=business.id, name=company_name).first()
        cb = (db.query(ContactBusiness).filter_by(business_id=business.id, company_id=company.id).first()
              if company else None)
        st = stage(pipe, stage_name)
        deal = Deal(business_id=business.id, pipeline_id=pipe.id, stage_id=st.id,
                    contact_business_id=cb.id if cb else None,
                    company_id=company.id if company else None, owner_user_id=owner.id,
                    title=title, currency="EUR", probability=st.probability, source="sample_seed",
                    next_action=next_action,
                    next_action_date=datetime.now(timezone.utc) + timedelta(days=1))
        deal.line_items = [DealLineItem(business_id=business.id, product_id=prod.id, name=prod.name,
                                        quantity=1, unit_price_minor=prod.price_minor, currency="EUR",
                                        interval=prod.pricing_model, setup_fee_minor=prod.setup_fee_minor,
                                        trial_days=prod.trial_days)]
        db.add(deal); db.flush()
        db.add(DealStageHistory(business_id=business.id, deal_id=deal.id, pipeline_id=pipe.id,
                                to_stage_id=st.id, to_stage_name=st.name,
                                actor_user_id=owner.id, note="Sample seed"))
    sample_deal(kh, kh_pipe, "Contacted", "Al-Noor Mosque (sample)", majlis,
                "Al-Noor Mosque — Majlis (sample)", "Follow up tomorrow")
    sample_deal(kh, kh_pipe, "Trial", "Bilal Centre (sample)", ummah,
                "Bilal Centre — Ummah trial (sample)", "Check trial progress")
    sample_deal(sw, sw_pipe, "New Lead", "Sample Store Kft. (sample)", starter,
                "Sample Store — Starter (sample)", "Send intro email")
    db.commit(); print("phase4 products/pipelines/sample deals seeded")



def seed_phase5(db, owner):
    """Labeled sample finance: Ahmed/Majlis subscription + paid setup invoice
    + expense, so Finance/dashboard can be evaluated. Idempotent."""
    from datetime import datetime, timedelta, timezone
    from .models import (Company, ContactBusiness, Expense, Invoice, Payment, Product,
                         Subscription)
    from .routers.finance import (build_invoice_lines, create_invoice,
                                  create_subscription_record, InvoiceLineIn,
                                  recompute_invoice)
    kh = db.query(Business).filter_by(slug="khutbif-ai").first()
    if not kh:
        return
    if db.query(Subscription).filter_by(business_id=kh.id, source="sample_seed").first():
        print("phase5 sample finance already seeded")
        return
    company = db.query(Company).filter_by(business_id=kh.id, name="Al-Noor Mosque (sample)").first()
    cb = (db.query(ContactBusiness).filter_by(business_id=kh.id, company_id=company.id).first()
          if company else None)
    majlis = db.query(Product).filter_by(business_id=kh.id, name="Majlis").first()
    moment = datetime.now(timezone.utc)
    start = moment - timedelta(days=20)
    sub = create_subscription_record(
        db, kh.id, name="Majlis (sample)", interval="monthly", unit_price_minor=4000,
        currency="EUR", contact_business_id=cb.id if cb else None,
        company_id=company.id if company else None,
        product_id=majlis.id if majlis else None, owner_user_id=owner.id,
        trial_days=0, start_at=start, source="sample_seed", actor_id=owner.id)
    sub.next_billing_at = sub.current_period_end
    invoice = create_invoice(
        db, kh.id,
        lines=build_invoice_lines(db, kh.id, [
            InvoiceLineIn(product_id=majlis.id if majlis else None,
                          subscription_id=sub.id, name="Majlis — setup fee (sample)",
                          unit_price_minor=9900),
            InvoiceLineIn(product_id=majlis.id if majlis else None,
                          subscription_id=sub.id, name="Majlis — first month (sample)",
                          unit_price_minor=4000)]),
        currency="EUR", contact_business_id=cb.id if cb else None,
        company_id=company.id if company else None, subscription_id=sub.id,
        owner_user_id=owner.id, issue_date=start, source="sample_seed", status="sent")
    invoice.sent_at = start
    db.add(Payment(business_id=kh.id, invoice_id=invoice.id, subscription_id=sub.id,
                   contact_business_id=cb.id if cb else None,
                   company_id=company.id if company else None, owner_user_id=owner.id,
                   amount_minor=invoice.total_minor, currency="EUR", method="bank_transfer",
                   status="succeeded", paid_at=moment - timedelta(days=2),
                   external_id="sample-seed-payment-1",
                   description="Sample seed payment", source="sample_seed",
                   category="Subscriptions"))
    db.flush()
    recompute_invoice(db, invoice)
    db.add(Expense(business_id=kh.id, category="Hosting/Software",
                   title="Sample VPS (sample)", vendor="Sample VPS (sample)",
                   status="paid", paid_at=moment - timedelta(days=3),
                   amount_minor=2000, currency="EUR",
                   expense_date=moment - timedelta(days=3),
                   recurring_interval="monthly", receipt_note="Sample seed expense",
                   source="sample_seed", created_by_user_id=owner.id))
    db.commit()
    print("phase5 sample finance seeded")




def seed_phase7(db, owner):
    """Sample email template/campaign draft/sequence + inactive Mailpit account.
    No real sends, no credentials. Idempotent, labeled sample_seed."""
    import json as _json
    from .models import (EmailCampaign, EmailSequence, EmailTemplate, SendingAccount,
                         SendingDomain, SequenceStep)
    kh = db.query(Business).filter_by(slug="khutbif-ai").first()
    if not kh: return
    def get_or_create(model, defaults=None, **kw):
        row = db.query(model).filter_by(**kw).first()
        if not row:
            row = model(**kw, **(defaults or {})); db.add(row); db.flush()
        return row
    account = get_or_create(SendingAccount,
        {"host": "mailpit", "port": 1025, "from_name": "Khutbif AI (sample)",
         "from_email": "outreach@khutbif.example", "daily_limit": 30,
         "is_active": False, "health_status": "unknown", "source": "sample_seed"},
        business_id=kh.id, name="Mailpit local (sample, inactive)")
    get_or_create(SendingDomain, {"dkim_selector": "default"},
                  business_id=kh.id, domain="khutbif.example")
    template = get_or_create(EmailTemplate,
        {"subject": "Assalamu alaikum {{first_name|there}} — live khutbah translation for {{company|your mosque}}",
         "body_html": "<p>Assalamu alaikum {{first_name|there}},</p><p>Many mosques use Khutbif AI to show live khutbah translation on their display. Would a short demo help {{company|your mosque}}?</p><p>{Jazakumullah khairan|Thank you} for your time.</p>",
         "body_text": "Assalamu alaikum {{first_name|there}}, many mosques use Khutbif AI for live khutbah translation on their display. Would a short demo help?",
         "category": "cold_outreach", "purpose": "campaign", "visibility": "shared",
         "variables": '["first_name", "company"]',
         "created_by_user_id": owner.id, "source": "sample_seed"},
        business_id=kh.id, name="Mosque outreach intro (sample)")
    get_or_create(EmailCampaign,
        {"status": "draft", "sending_account_id": account.id, "template_id": template.id,
         "subject": template.subject, "body_html": template.body_html,
         "body_text": template.body_text, "audience_type": "all_subscribed",
         "created_by_user_id": owner.id, "source": "sample_seed"},
        business_id=kh.id, name="Mosque outreach campaign (sample draft)")
    seq = get_or_create(EmailSequence,
        {"status": "draft", "sending_account_ids": _json.dumps([account.id]),
         "window_start_hour": 9, "window_end_hour": 17,
         "created_by_user_id": owner.id, "source": "sample_seed"},
        business_id=kh.id, name="Mosque cold outreach (sample)")
    if not db.query(SequenceStep).filter_by(sequence_id=seq.id).first():
        steps = [
            (0, "Live khutbah translation for {{company|your mosque}}",
             "<p>Assalamu alaikum {{first_name|there}},</p><p>Khutbif AI shows live khutbah translation on the mosque display, so everyone can follow. Open to a 10-minute demo?</p>"),
            (3, "Quick follow-up, {{first_name|there}}",
             "<p>Just floating this up — happy to show how it works on your existing TV/display.</p>"),
            (7, "Should I close the loop?",
             "<p>If translation is not a priority right now, no problem at all. {Jazakumullah khairan|Thank you}.</p>"),
        ]
        for i, (delay, subject, body) in enumerate(steps):
            db.add(SequenceStep(business_id=kh.id, sequence_id=seq.id, sort_order=i,
                                delay_days=delay, subject=subject, body_html=body,
                                body_text=""))
    db.commit(); print("sample email seeded")


def seed_phase8(db, owner):
    """Sample inbox conversations (interested/question/not-interested) linked
    to sample contacts/deals + inactive sample mailbox. No credentials.
    Idempotent, labeled sample_seed."""
    import json as _json
    from datetime import datetime, timedelta, timezone
    from .inbox_service import normalize_subject
    from .models import (Company, ContactBusiness, Conversation, Deal,
                         InboxMessage, Mailbox, SendingAccount)
    def biz(slug): return db.query(Business).filter_by(slug=slug).first()
    kh, sw = biz("khutbif-ai"), biz("sellwithmi")
    if not kh: return
    account = db.query(SendingAccount).filter_by(business_id=kh.id, source="sample_seed").first()
    mailbox = db.query(Mailbox).filter_by(business_id=kh.id, name="Outreach inbox (sample, inactive)").first()
    if not mailbox:
        mailbox = Mailbox(business_id=kh.id, name="Outreach inbox (sample, inactive)",
                          email_address="outreach@khutbif.example", imap_host="localhost",
                          imap_port=993, folder="INBOX",
                          sending_account_id=account.id if account else None,
                          is_active=False, sync_status="disabled", source="sample_seed")
        db.add(mailbox); db.flush()
    moment = datetime.now(timezone.utc)
    samples = [
        (kh, "Al-Noor Mosque (sample)", "interested",
         "Re: Live khutbah translation for Al-Noor Mosque (sample)",
         "Assalamu alaikum, this sounds very interesting. Can we have a short call this week? Our jumu'ah khutbah is in Arabic and Urdu, and our congregation would benefit greatly from live translation. (sample)",
         "<p>Assalamu alaikum, this sounds <strong>very interesting</strong>. Can we have a short call this week?</p><p>Our congregation would benefit greatly from live translation. (sample)</p>", 2),
        (kh, "Bilal Centre (sample)", "question",
         "Re: Khutbif AI trial (sample)",
         "JazakAllah khair for reaching out. Quick question: does it work with our existing TV display, and which languages are supported? (sample)",
         "<p>JazakAllah khair for reaching out. Quick question: does it work with our existing TV display, and which languages are supported? (sample)</p>", 5),
    ]
    if sw:
        samples.append(
            (sw, "Sample Store Kft. (sample)", "not_interested",
             "Re: Sellwithmi intro (sample)",
             "Please remove me from your list. Not relevant for us right now. (sample)",
             "<p>Please remove me from your list. Not relevant for us right now. (sample)</p>", 26))
    for business, company_name, classification, subject, text, html_body, hours_ago in samples:
        if db.query(Conversation).filter_by(business_id=business.id, subject=subject).first():
            continue
        company = db.query(Company).filter_by(business_id=business.id, name=company_name).first()
        cb = (db.query(ContactBusiness).filter_by(business_id=business.id, company_id=company.id).first()
              if company else None)
        deal = (db.query(Deal).filter_by(business_id=business.id, contact_business_id=cb.id).first()
                if cb else None)
        received = moment - timedelta(hours=hours_ago)
        conv = Conversation(
            business_id=business.id,
            mailbox_id=mailbox.id if business.id == kh.id else None,
            contact_business_id=cb.id if cb else None,
            deal_id=deal.id if deal else None, subject=subject,
            normalized_subject=normalize_subject(subject),
            participant_email=cb.contact.email if cb and cb.contact else None,
            participant_name=(f"{cb.contact.first_name} {cb.contact.last_name}".strip()
                              if cb and cb.contact else None),
            classification=classification, classification_source="heuristic",
            assigned_user_id=owner.id, unread_count=1, needs_reply=True,
            last_message_at=received, last_inbound_at=received, source="sample_seed")
        db.add(conv); db.flush()
        db.add(InboxMessage(
            business_id=business.id, conversation_id=conv.id,
            mailbox_id=conv.mailbox_id, direction="inbound",
            from_email=conv.participant_email or "", from_name=conv.participant_name,
            to_emails=_json.dumps(["outreach@khutbif.example"]),
            subject=subject, body_text=text, body_html=html_body,
            snippet=text[:280], message_id=f"<sample-{conv.id}@example>",
            classification=classification, status="received", received_at=received))
    db.commit(); print("sample inbox seeded")

def seed_phase9(db, owner):
    """Draft automation templates for Khutbif (never auto-active). Idempotent."""
    import json as _json
    from .automation_service import automation_templates
    from .models import Automation
    kh = db.query(Business).filter_by(slug="khutbif-ai").first()
    if not kh: return
    for t in automation_templates():
        if db.query(Automation).filter_by(business_id=kh.id, template_key=t["key"],
                                          source="sample_seed").first():
            continue
        db.add(Automation(
            business_id=kh.id, name=t["name"], description=t["description"],
            status="draft", trigger_type=t["trigger_type"],
            trigger_config=_json.dumps(t["trigger_config"]),
            conditions=_json.dumps(t["conditions"]), steps=_json.dumps(t["steps"]),
            reentry_policy=t["reentry_policy"], cooldown_days=t["cooldown_days"],
            is_template=True, template_key=t["key"], source="sample_seed",
            created_by_user_id=owner.id))
    db.commit(); print("sample automations seeded (draft templates)")


def seed_phase10(db, owner):
    """Project templates per business + labeled sample project/tasks.
    Idempotent, sample_seed source."""
    from datetime import datetime, timedelta, timezone
    from .models import Company, ContactBusiness, Deal, Project, Subscription, Task
    from .project_service import create_task_record, ensure_templates, instantiate_template
    def biz(slug): return db.query(Business).filter_by(slug=slug).first()
    kh, sw, ag = biz("khutbif-ai"), biz("sellwithmi"), biz("agency-services")
    for business in (kh, sw, ag):
        if business:
            ensure_templates(db, business.id, owner.id)
    db.commit()
    if not kh:
        return
    if db.query(Project).filter_by(business_id=kh.id, source="sample_seed").first():
        print("phase10 sample project already seeded")
        return
    templates = {t.template_key: t for t in ensure_templates(db, kh.id, owner.id)}
    company = db.query(Company).filter_by(business_id=kh.id, name="Al-Noor Mosque (sample)").first()
    cb = (db.query(ContactBusiness).filter_by(business_id=kh.id, company_id=company.id).first()
          if company else None)
    deal = (db.query(Deal).filter_by(business_id=kh.id, contact_business_id=cb.id).first()
            if cb else None)
    sub = db.query(Subscription).filter_by(business_id=kh.id, source="sample_seed").first()
    project = instantiate_template(
        db, kh.id, templates["khutbif_mosque_onboarding"],
        name="Al-Noor Mosque onboarding (sample)", actor_id=owner.id,
        contact_business_id=cb.id if cb else None,
        company_id=company.id if company else None,
        deal_id=deal.id if deal else None,
        subscription_id=sub.id if sub else None, owner_user_id=owner.id,
        source="sample_seed")
    project.budget_minutes = 600
    project.budget_amount_minor = 50000
    project.hourly_rate_minor = 5000
    project.cost_rate_minor = 2500
    project.due_at = datetime.now(timezone.utc) + timedelta(days=14)
    # Standalone CRM task sample.
    if not db.query(Task).filter_by(business_id=kh.id, title="Follow up Al-Noor demo (sample)").first():
        create_task_record(
            db, kh.id, title="Follow up Al-Noor demo (sample)", actor_id=owner.id,
            contact_business_id=cb.id if cb else None,
            company_id=company.id if company else None,
            deal_id=deal.id if deal else None, priority="high",
            due_at=datetime.now(timezone.utc) + timedelta(days=1),
            estimate_minutes=15, labels=["follow-up"],
            assignee_ids=[owner.id], source="sample_seed")
    db.commit(); print("sample projects seeded")


if __name__ == "__main__": main()
