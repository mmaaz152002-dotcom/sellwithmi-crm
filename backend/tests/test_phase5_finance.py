"""Phase 5 tests: subscriptions, invoices, payments, expenses, finance math."""
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from app.main import app

H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}


def setup():
    if _state:
        return _state
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text
    _state["owner_id"] = r.json()["user"]["id"]

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase5 Khutbif"), biz("Phase5 Sellwithmi")
    return _state


def kh():
    return setup()["KH"]


def sw():
    return setup()["SW"]


def make_won_deal():
    """Yearly €480 plan (no trial) + €99 setup + €90 one-time, deal won."""
    pipe = client.post(f"/api/v1/businesses/{kh()}/pipelines", json={
        "name": "P5 Outreach", "is_default": True, "stages": [
            {"name": "New Lead", "probability": 10},
            {"name": "Won", "color": "#00B14F", "probability": 100, "is_won": True},
            {"name": "Lost", "color": "#DC2626", "probability": 0, "is_lost": True}]},
        headers=H).json()
    product = client.post(f"/api/v1/businesses/{kh()}/products", json={
        "name": "Majlis Yearly P5", "product_type": "saas_plan",
        "pricing_model": "yearly", "price_minor": 48000, "currency": "EUR",
        "setup_fee_minor": 9900, "trial_days": 0, "vat_rate_bps": 0}, headers=H).json()
    contact = client.post(f"/api/v1/businesses/{kh()}/contacts", json={
        "first_name": "Ahmed", "last_name": "Finance",
        "email": "ahmed-p5@alnoor.example", "source": "cold_email"}, headers=H).json()
    stages = {s["name"]: s for s in pipe["stages"]}
    deal = client.post(f"/api/v1/businesses/{kh()}/deals", json={
        "title": "Al-Noor — Majlis Yearly P5", "pipeline_id": pipe["id"],
        "stage_id": stages["New Lead"]["id"], "contact_business_id": contact["id"],
        "owner_user_id": setup()["owner_id"], "currency": "EUR",
        "line_items": [{"product_id": product["id"]},
                       {"name": "Extra display", "quantity": 1,
                        "unit_price_minor": 9000, "interval": "one_time"}]},
        headers=H).json()
    won = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/move",
                      json={"stage_id": stages["Won"]["id"]}, headers=H)
    assert won.status_code == 200 and won.json()["status"] == "won", won.text
    _state.update({"pipe": pipe, "product": product, "contact": contact, "deal": deal})
    return deal


def test_won_deal_creates_subscription_and_invoice():
    deal = make_won_deal()
    r = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/create-finance",
                    headers=H)
    assert r.status_code == 201, r.text
    subs, invoice = r.json()["subscriptions"], r.json()["invoice"]
    assert len(subs) == 1
    sub = subs[0]
    _state["sub"], _state["invoice"] = sub, invoice
    # yearly €480 counts as €40 MRR
    assert sub["status"] == "active" and sub["interval"] == "yearly"
    assert sub["mrr_minor"] == 4000 and sub["period_amount_minor"] == 48000
    # invoice = setup €99 + first year €480 + one-time €90 = €669
    assert invoice["total_minor"] == 66900 and invoice["status"] == "draft"
    assert invoice["number"].startswith("INV-")
    # second conversion is rejected (no duplicates)
    again = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/create-finance",
                        headers=H)
    assert again.status_code == 409
    # isolation: nothing in the other business
    assert client.get(f"/api/v1/businesses/{sw()}/subscriptions").json() == []
    assert client.get(f"/api/v1/businesses/{sw()}/invoices").json() == []
    cross = client.get(f"/api/v1/businesses/{sw()}/subscriptions/{sub['id']}")
    assert cross.status_code == 404


def test_invoice_vat_numbering_send_and_pdf():
    r = client.post(f"/api/v1/businesses/{kh()}/invoices", json={
        "contact_business_id": _state["contact"]["id"], "currency": "EUR",
        "line_items": [{"name": "Consulting", "quantity": 2,
                        "unit_price_minor": 10000, "vat_rate_bps": 2700}]}, headers=H)
    assert r.status_code == 201, r.text
    inv = r.json()
    _state["vat_invoice"] = inv
    # 2 x €100 = €200 subtotal, 27% VAT = €54, total €254
    assert inv["subtotal_minor"] == 20000 and inv["vat_minor"] == 5400
    assert inv["total_minor"] == 25400 and inv["balance_minor"] == 25400
    # numbering increments per business
    assert inv["number"] != _state["invoice"]["number"]
    sent = client.post(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}/send", headers=H)
    assert sent.status_code == 200 and sent.json()["status"] == "sent"
    # sent invoices are no longer editable
    patch = client.patch(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}",
                         json={"notes": "x"}, headers=H)
    assert patch.status_code == 422
    pdf = client.get(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert "application/pdf" in pdf.headers["content-type"]


def test_payment_partial_then_paid_refund_and_ltv():
    inv = _state["invoice"]
    client.post(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}/send", headers=H)
    partial = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "invoice_id": inv["id"], "amount_minor": 20000, "currency": "EUR",
        "method": "bank_transfer"}, headers=H)
    assert partial.status_code == 201, partial.text
    got = client.get(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}").json()
    assert got["status"] == "partially_paid" and got["amount_paid_minor"] == 20000
    assert got["balance_minor"] == 46900
    # overpayment rejected
    over = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "invoice_id": inv["id"], "amount_minor": 46901, "currency": "EUR"}, headers=H)
    assert over.status_code == 422
    rest = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "invoice_id": inv["id"], "amount_minor": 46900, "currency": "EUR",
        "method": "stripe", "external_id": "p5-pay-1"}, headers=H)
    assert rest.status_code == 201, rest.text
    _state["payment"] = rest.json()
    got = client.get(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}").json()
    assert got["status"] == "paid" and got["balance_minor"] == 0 and got["paid_at"]
    # idempotent replay with same external_id returns the same payment
    replay = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "invoice_id": inv["id"], "amount_minor": 46900, "currency": "EUR",
        "method": "stripe", "external_id": "p5-pay-1"}, headers=H)
    assert replay.json()["id"] == rest.json()["id"]
    # contact finance: LTV = €669 collected, MRR €40, nothing outstanding on this invoice
    fin = client.get(
        f"/api/v1/businesses/{kh()}/contacts/{_state['contact']['id']}/finance").json()
    assert fin["ltv_minor"] == 66900 and fin["mrr_minor"] == 4000
    assert fin["outstanding_minor"] == 25400  # the unpaid VAT invoice
    assert fin["next_billing_at"] and fin["last_payment_at"]
    # refund €69 -> invoice back to partially paid, LTV drops to €600
    refund = client.post(
        f"/api/v1/businesses/{kh()}/payments/{rest.json()['id']}/refund",
        json={"amount_minor": 6900, "reason": "Goodwill"}, headers=H)
    assert refund.status_code == 201 and refund.json()["status"] == "refunded"
    got = client.get(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}").json()
    assert got["status"] == "partially_paid" and got["amount_paid_minor"] == 60000
    fin = client.get(
        f"/api/v1/businesses/{kh()}/contacts/{_state['contact']['id']}/finance").json()
    assert fin["ltv_minor"] == 60000
    # refund beyond refundable rejected
    too_much = client.post(
        f"/api/v1/businesses/{kh()}/payments/{rest.json()['id']}/refund",
        json={"amount_minor": 40001}, headers=H)
    assert too_much.status_code == 422


def test_failed_payment_past_due_and_recovery():
    sub = _state["sub"]
    failed = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "subscription_id": sub["id"], "amount_minor": 48000, "currency": "EUR",
        "method": "card", "status": "failed"}, headers=H)
    assert failed.status_code == 201, failed.text
    got = client.get(f"/api/v1/businesses/{kh()}/subscriptions/{sub['id']}").json()
    assert got["status"] == "past_due"
    types = [e["event_type"] for e in got["events"]]
    assert "payment_failed" in types and "dunning" in types
    # MRR still counts while past_due
    assert got["mrr_minor"] == 4000
    recovered = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "subscription_id": sub["id"], "amount_minor": 100, "currency": "EUR",
        "method": "card", "status": "succeeded"}, headers=H)
    assert recovered.status_code == 201
    got = client.get(f"/api/v1/businesses/{kh()}/subscriptions/{sub['id']}").json()
    assert got["status"] == "active"


def test_subscription_lifecycle_and_plan_change():
    sub = _state["sub"]
    paused = client.post(f"/api/v1/businesses/{kh()}/subscriptions/{sub['id']}/pause",
                         headers=H)
    assert paused.json()["status"] == "paused" and paused.json()["mrr_minor"] == 0
    resumed = client.post(f"/api/v1/businesses/{kh()}/subscriptions/{sub['id']}/resume",
                          headers=H)
    assert resumed.json()["status"] == "active" and resumed.json()["mrr_minor"] == 4000
    # upgrade to €600/year -> €50 MRR, expansion recorded
    changed = client.post(f"/api/v1/businesses/{kh()}/subscriptions/{sub['id']}/change-plan",
                          json={"name": "Ummah Yearly P5", "unit_price_minor": 60000},
                          headers=H)
    assert changed.status_code == 200, changed.text
    assert changed.json()["mrr_minor"] == 5000
    events = [e for e in changed.json()["events"] if e["event_type"] == "plan_changed"]
    assert events and events[0]["details"]["mrr_delta_minor"] == 1000
    # trial subscription counts €0 MRR
    trial = client.post(f"/api/v1/businesses/{kh()}/subscriptions", json={
        "contact_business_id": _state["contact"]["id"], "name": "Trial plan P5",
        "interval": "monthly", "unit_price_minor": 3000, "trial_days": 14}, headers=H)
    assert trial.status_code == 201, trial.text
    assert trial.json()["status"] == "trial" and trial.json()["mrr_minor"] == 0
    _state["trial_sub"] = trial.json()
    cancelled = client.post(
        f"/api/v1/businesses/{kh()}/subscriptions/{trial.json()['id']}/cancel",
        json={"reason": "Not needed"}, headers=H)
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancel_reason"] == "Not needed"


def test_renewal_job_idempotent_and_overdue():
    # subscription whose next billing is in the past
    past = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    sub = client.post(f"/api/v1/businesses/{kh()}/subscriptions", json={
        "contact_business_id": _state["contact"]["id"], "name": "Renewal plan P5",
        "interval": "monthly", "unit_price_minor": 4000, "trial_days": 0,
        "start_at": past}, headers=H)
    assert sub.status_code == 201, sub.text
    _state["renewal_sub"] = sub.json()
    first = client.post(f"/api/v1/businesses/{kh()}/finance/run-renewals", headers=H)
    assert first.status_code == 200, first.text
    # start 40 days ago monthly -> 2 due periods invoiced
    assert first.json()["invoices_created"] >= 2
    invoices = client.get(f"/api/v1/businesses/{kh()}/invoices").json()
    renewal_invoices = [i for i in invoices
                        if i["subscription_id"] == sub.json()["id"]]
    assert len(renewal_invoices) == 2
    # oldest renewal invoice is already past due -> marked overdue by the job
    assert {i["status"] for i in renewal_invoices} <= {"sent", "overdue"}
    assert any(i["status"] == "overdue" for i in renewal_invoices)
    assert all(i["total_minor"] == 4000 for i in renewal_invoices)
    # second run creates nothing new
    second = client.post(f"/api/v1/businesses/{kh()}/finance/run-renewals", headers=H)
    assert second.json()["invoices_created"] == 0
    invoices_after = client.get(f"/api/v1/businesses/{kh()}/invoices").json()
    assert len([i for i in invoices_after
                if i["subscription_id"] == sub.json()["id"]]) == 2
    # overdue: sent invoice with past due date gets marked
    overdue_inv = client.post(f"/api/v1/businesses/{kh()}/invoices", json={
        "contact_business_id": _state["contact"]["id"], "currency": "EUR",
        "due_date": (datetime.now(timezone.utc) - timedelta(days=5)).isoformat(),
        "line_items": [{"name": "Late fee", "unit_price_minor": 1000}]}, headers=H).json()
    client.post(f"/api/v1/businesses/{kh()}/invoices/{overdue_inv['id']}/send", headers=H)
    client.post(f"/api/v1/businesses/{kh()}/finance/run-renewals", headers=H)
    got = client.get(f"/api/v1/businesses/{kh()}/invoices/{overdue_inv['id']}").json()
    assert got["status"] == "overdue" and got["is_overdue"] is True


def test_expenses_and_finance_summary_math():
    exp = client.post(f"/api/v1/businesses/{kh()}/expenses", json={
        "category": "Hosting", "vendor": "VPS P5", "amount_minor": 2000,
        "currency": "EUR", "recurring_interval": "monthly"}, headers=H)
    assert exp.status_code == 201, exp.text
    patched = client.patch(f"/api/v1/businesses/{kh()}/expenses/{exp.json()['id']}",
                           json={"amount_minor": 2500}, headers=H)
    assert patched.json()["amount_minor"] == 2500
    summary = client.get(f"/api/v1/businesses/{kh()}/finance/summary").json()
    # MRR: upgraded sub €50 + renewal sub €40 = €90 (trial cancelled)
    assert summary["mrr_minor"] == 9000, summary
    assert summary["arr_minor"] == 108000
    # collected: €600 net on won invoice + €1 recovery = €601
    assert summary["collected_total_minor"] == 60100
    assert summary["collected_month_minor"] == 60100
    assert summary["expenses_total_minor"] == 2500
    assert summary["profit_total_minor"] == 60100 - 2500
    # outstanding: VAT invoice €254 + renewal 2x€40 + overdue €10 + refunded balance €69
    assert summary["outstanding_minor"] == 25400 + 8000 + 1000 + 6900
    assert summary["overdue_minor"] >= 1000
    assert summary["expansion_mrr_month_minor"] == 1000
    # revenue by person: owner collected everything
    people = {r["name"]: r["amount_minor"] for r in summary["revenue_by_person"]}
    assert sum(people.values()) == 60100
    # revenue by product reconciles with collected total
    products = summary["revenue_by_product"]
    assert sum(r["amount_minor"] for r in products) == 60100
    # revenue per contact
    contacts = summary["revenue_per_contact"]
    ahmed = next(c for c in contacts
                 if c["contact_business_id"] == _state["contact"]["id"])
    assert ahmed["ltv_minor"] == 60100 and ahmed["mrr_minor"] == 9000
    # all-businesses summary aggregates only authorized businesses
    all_summary = client.get("/api/v1/finance/summary").json()
    assert all_summary["collected_total_minor"] >= 60100
    all_subs = client.get("/api/v1/finance/subscriptions").json()
    assert any(s["id"] == _state["sub"]["id"] for s in all_subs)
    # delete expense
    deleted = client.delete(f"/api/v1/businesses/{kh()}/expenses/{exp.json()['id']}",
                            headers=H)
    assert deleted.status_code == 200
    assert client.get(f"/api/v1/businesses/{kh()}/expenses").json() == []


def test_finance_permissions_viewer_and_sales_denied():
    from app.db import SessionLocal
    from app.models import ActionToken
    from app.security import hash_token
    db = SessionLocal()
    for role in ("viewer", "sales", "finance"):
        db.add(ActionToken(
            kind="invite", email=f"p5{role}@test.hu",
            token_hash=hash_token(f"p5-{role}-token"), business_id=kh(), role=role,
            expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    db.commit()
    db.close()
    for role in ("viewer", "sales"):
        c = TestClient(app)
        r = c.post("/api/v1/auth/invite/accept", json={
            "token": f"p5-{role}-token", "name": role.title(),
            "password": "Password123!"})
        assert r.status_code == 200, r.text
        assert c.get(f"/api/v1/businesses/{kh()}/finance/summary").status_code == 403
        assert c.get(f"/api/v1/businesses/{kh()}/subscriptions").status_code == 403
        assert c.get(f"/api/v1/businesses/{kh()}/invoices").status_code == 403
        assert c.get(
            f"/api/v1/businesses/{kh()}/contacts/{_state['contact']['id']}/finance"
        ).status_code == 403
        assert c.post(f"/api/v1/businesses/{kh()}/payments", json={
            "amount_minor": 100, "currency": "EUR"}, headers=H).status_code == 403
        # all-businesses finance is empty for them (no finance.view anywhere)
        assert c.get("/api/v1/finance/subscriptions").json() == []
        assert c.get("/api/v1/finance/summary").json()["collected_total_minor"] == 0
    # finance role can read and write
    c = TestClient(app)
    r = c.post("/api/v1/auth/invite/accept", json={
        "token": "p5-finance-token", "name": "Finance", "password": "Password123!"})
    assert r.status_code == 200, r.text
    assert c.get(f"/api/v1/businesses/{kh()}/finance/summary").status_code == 200
    assert c.post(f"/api/v1/businesses/{kh()}/expenses", json={
        "category": "Tools", "amount_minor": 500, "currency": "EUR"},
        headers=H).status_code == 201
    # but finance role has no access to the other business at all
    assert c.get(f"/api/v1/businesses/{sw()}/finance/summary").status_code == 404
