"""Won-deal Paid: payment status moves real collected money/MRR, partial
+ outstanding, safe reversal, invoice double-count reconciliation, bulk,
permissions/isolation. Each test uses a fresh business so finance totals
start at zero."""
import itertools
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import app

H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
_counter = itertools.count(1)

# Monthly plan 50.00 + setup 100.00 + one-time 200.00 => due 350.00.
DUE = 35000


def setup():
    if _state:
        return _state
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu",
                          "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu",
                              "password": "Password123!"})
    assert r.status_code == 200, r.text
    _state["owner_id"] = r.json()["user"]["id"]
    return _state


def fresh():
    """New business + pipeline + contact; returns context dict."""
    setup()
    n = next(_counter)
    biz = client.post("/api/v1/businesses",
                      json={"name": f"WonPaid {n}"}, headers=H).json()["id"]
    pipe = client.post(f"/api/v1/businesses/{biz}/pipelines", json={
        "name": "Sales", "is_default": True, "stages": [
            {"name": "New Lead", "probability": 10},
            {"name": "Won", "color": "#00B14F", "probability": 100,
             "is_won": True},
            {"name": "Lost", "color": "#DC2626", "probability": 0,
             "is_lost": True}]}, headers=H).json()
    contact = client.post(f"/api/v1/businesses/{biz}/contacts", json={
        "first_name": "Ahmed", "last_name": f"Paid{n}",
        "email": f"ahmed-wonpaid-{n}@example.com",
        "source": "cold_email"}, headers=H).json()
    stages = {s["name"]: s for s in pipe["stages"]}
    return {"biz": biz, "pipe": pipe, "stages": stages, "contact": contact}


def make_deal(ctx, title="Won deal", line_items=None, stage="New Lead",
              **extra):
    items = line_items if line_items is not None else [
        {"name": "Majlis Monthly", "quantity": 1, "unit_price_minor": 5000,
         "interval": "monthly", "setup_fee_minor": 10000},
        {"name": "Display install", "quantity": 1,
         "unit_price_minor": 20000, "interval": "one_time"}]
    r = client.post(f"/api/v1/businesses/{ctx['biz']}/deals", json={
        "title": title, "pipeline_id": ctx["pipe"]["id"],
        "stage_id": ctx["stages"][stage]["id"],
        "contact_business_id": ctx["contact"]["id"],
        "owner_user_id": setup()["owner_id"], "currency": "EUR",
        "line_items": items, **extra}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def win(ctx, deal, **extra):
    r = client.post(
        f"/api/v1/businesses/{ctx['biz']}/deals/{deal['id']}/move",
        json={"stage_id": ctx["stages"]["Won"]["id"], **extra}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def mark(ctx, deal, payload, who=None):
    return (who or client).post(
        f"/api/v1/businesses/{ctx['biz']}/deals/{deal['id']}/payment-status",
        json=payload, headers=H)


def summary(ctx):
    r = client.get(f"/api/v1/businesses/{ctx['biz']}/finance/summary")
    assert r.status_code == 200, r.text
    return r.json()


def payments(ctx):
    return client.get(f"/api/v1/businesses/{ctx['biz']}/payments").json()


def subscriptions(ctx):
    return client.get(
        f"/api/v1/businesses/{ctx['biz']}/subscriptions").json()


def get_deal(ctx, deal):
    return client.get(
        f"/api/v1/businesses/{ctx['biz']}/deals/{deal['id']}").json()


def test_won_unpaid_no_collected_change_and_filters():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx))
    assert deal["status"] == "won"
    assert deal["payment_status"] == "unpaid"
    assert deal["amount_due_minor"] == DUE
    assert deal["amount_paid_minor"] == 0
    assert deal["amount_outstanding_minor"] == DUE
    fin = summary(ctx)
    assert fin["collected_total_minor"] == 0
    assert fin["mrr_minor"] == 0
    assert fin["outstanding_minor"] == DUE
    assert fin["won_deal_outstanding_minor"] == DUE
    assert payments(ctx) == []
    # won-unpaid list + board filters
    listed = client.get(
        f"/api/v1/businesses/{ctx['biz']}/deals"
        "?payment_status=won_unpaid").json()
    assert [d["id"] for d in listed["items"]] == [deal["id"]]
    listed = client.get(
        f"/api/v1/businesses/{ctx['biz']}/deals"
        "?payment_status=outstanding").json()
    assert [d["id"] for d in listed["items"]] == [deal["id"]]
    board = client.get(
        f"/api/v1/businesses/{ctx['biz']}/pipelines/{ctx['pipe']['id']}"
        "/board?payment_status=won_unpaid").json()
    won_col = next(c for c in board["columns"] if c["name"] == "Won")
    assert [d["id"] for d in won_col["deals"]] == [deal["id"]]
    assert won_col["deals"][0]["payment_status"] == "unpaid"
    dash = client.get(
        f"/api/v1/businesses/{ctx['biz']}/analytics/dashboard"
        "?period=30d").json()
    assert dash["outstanding_minor"] == DUE
    assert dash["won_deal_outstanding_minor"] == DUE
    assert dash["kpis"]["won_in_period"] == 1  # funnel/win-rate unchanged


def test_mark_paid_moves_collected_profit_mrr_ledger_contact():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx))
    paid_at = datetime.now(timezone.utc).isoformat()
    r = mark(ctx, deal, {"payment_status": "paid",
                         "payment_method": "bank",
                         "payment_paid_at": paid_at})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payment_status"] == "paid"
    assert body["payment_method"] == "bank_transfer"
    assert body["amount_paid_minor"] == DUE
    assert body["amount_outstanding_minor"] == 0
    assert body["payment"]["payment_id"]
    assert body["subscription_status"] == "active"

    fin = summary(ctx)
    assert fin["collected_total_minor"] == DUE
    assert fin["profit_total_minor"] == DUE
    assert fin["mrr_minor"] == 5000
    assert fin["outstanding_minor"] == 0

    subs = subscriptions(ctx)
    assert len(subs) == 1
    assert subs[0]["status"] == "active" and subs[0]["source"] == "won_deal"
    assert subs[0]["deal_id"] == deal["id"]
    assert subs[0]["mrr_minor"] == 5000
    assert subs[0]["next_billing_at"] > subs[0]["current_period_start"]

    ledger = client.get(
        f"/api/v1/businesses/{ctx['biz']}/finance/ledger").json()
    rows = [i for i in ledger["items"] if i["source"] == "deal"]
    assert len(rows) == 1
    assert rows[0]["amount_minor"] == DUE and rows[0]["status"] == "paid"
    assert ledger["totals_by_currency"]["EUR"]["income_minor"] == DUE

    contact_fin = client.get(
        f"/api/v1/businesses/{ctx['biz']}/contacts/"
        f"{ctx['contact']['id']}/finance").json()
    assert contact_fin["ltv_minor"] == DUE
    assert contact_fin["mrr_minor"] == 5000
    assert contact_fin["outstanding_minor"] == 0

    # Idempotent re-mark: no second payment, no duplicate subscription.
    r = mark(ctx, deal, {"payment_status": "paid",
                         "payment_method": "bank",
                         "payment_paid_at": paid_at})
    assert r.status_code == 200, r.text
    assert r.json()["payment"]["changed"] is False
    assert len([p for p in payments(ctx)
                if p["status"] == "succeeded"]) == 1
    assert len(subscriptions(ctx)) == 1
    assert summary(ctx)["collected_total_minor"] == DUE


def test_partial_collected_outstanding_and_edit():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx))
    r = mark(ctx, deal, {"status": "partially_paid", "amount_minor": 10000,
                         "method": "cash"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payment_status"] == "partial"
    assert body["payment_method"] == "cash"
    assert body["amount_paid_minor"] == 10000
    assert body["amount_outstanding_minor"] == DUE - 10000
    fin = summary(ctx)
    assert fin["collected_total_minor"] == 10000
    assert fin["outstanding_minor"] == DUE - 10000
    assert fin["mrr_minor"] == 5000  # subscription starts on partial too

    # Edit the partial amount: old deal payment voided, one replacement.
    r = mark(ctx, deal, {"payment_status": "partial",
                         "payment_amount_minor": 15000,
                         "payment_method": "card"})
    assert r.status_code == 200, r.text
    assert summary(ctx)["collected_total_minor"] == 15000
    deal_pays = [p for p in payments(ctx) if p["source"] == "deal"]
    assert sorted(p["status"] for p in deal_pays) == ["succeeded", "void"]
    assert len(subscriptions(ctx)) == 1

    # Partial without amount is rejected; partial >= due becomes paid.
    assert mark(ctx, deal, {"payment_status": "partial"}).status_code == 422
    r = mark(ctx, deal, {"payment_status": "partial",
                         "payment_amount_minor": DUE})
    assert r.status_code == 200 and r.json()["payment_status"] == "paid"
    assert summary(ctx)["collected_total_minor"] == DUE
    listed = client.get(
        f"/api/v1/businesses/{ctx['biz']}/deals"
        "?payment_status=outstanding").json()
    assert listed["items"] == []


def test_reversal_unpaid_reopen_and_remark():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx))
    assert mark(ctx, deal, {"payment_status": "paid"}).status_code == 200
    assert summary(ctx)["collected_total_minor"] == DUE

    r = mark(ctx, deal, {"payment_status": "unpaid"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payment_status"] == "unpaid"
    assert body["payment_method"] is None and body["paid_at"] is None
    assert body["amount_outstanding_minor"] == DUE
    fin = summary(ctx)
    assert fin["collected_total_minor"] == 0 and fin["mrr_minor"] == 0
    assert fin["outstanding_minor"] == DUE
    subs = subscriptions(ctx)
    assert len(subs) == 1 and subs[0]["status"] == "cancelled"
    assert [p["status"] for p in payments(ctx)] == ["void"]

    # Re-mark paid reactivates the same subscription (no duplicate).
    assert mark(ctx, deal, {"payment_status": "paid",
                            "payment_method": "other"}).status_code == 200
    subs = subscriptions(ctx)
    assert len(subs) == 1 and subs[0]["status"] == "active"
    assert summary(ctx)["collected_total_minor"] == DUE

    # Reopen reverses safely too.
    r = client.post(f"/api/v1/businesses/{ctx['biz']}/deals/{deal['id']}"
                    "/reopen", json={}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"
    assert r.json()["payment_status"] == "unpaid"
    fin = summary(ctx)
    assert fin["collected_total_minor"] == 0 and fin["mrr_minor"] == 0
    assert subscriptions(ctx)[0]["status"] == "cancelled"


def test_move_out_of_won_reverses():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx))
    assert mark(ctx, deal, {"payment_status": "paid"}).status_code == 200
    r = client.post(f"/api/v1/businesses/{ctx['biz']}/deals/{deal['id']}"
                    "/move",
                    json={"stage_id": ctx["stages"]["New Lead"]["id"]},
                    headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "open"
    assert r.json()["payment_status"] == "unpaid"
    assert summary(ctx)["collected_total_minor"] == 0


def test_double_count_deal_paid_then_invoice_paid():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx))
    assert mark(ctx, deal, {"payment_status": "paid",
                            "payment_method": "bank"}).status_code == 200
    # Invoice created afterwards (create-finance reuses the subscription).
    r = client.post(f"/api/v1/businesses/{ctx['biz']}/deals/{deal['id']}"
                    "/create-finance", headers=H)
    assert r.status_code == 201, r.text
    invoice = r.json()["invoice"]
    assert invoice["total_minor"] == DUE
    assert len(r.json()["subscriptions"]) == 1
    assert len(subscriptions(ctx)) == 1
    client.post(f"/api/v1/businesses/{ctx['biz']}/invoices/"
                f"{invoice['id']}/send", headers=H)
    # Open invoice counts outstanding once (deal excluded), but the deal
    # is paid so outstanding is the invoice balance only... the linked
    # deal payment is not on the invoice yet, so balance = DUE.
    fin = summary(ctx)
    assert fin["outstanding_minor"] == DUE
    assert fin["won_deal_outstanding_minor"] == 0

    pay = client.post(f"/api/v1/businesses/{ctx['biz']}/payments", json={
        "invoice_id": invoice["id"], "amount_minor": DUE,
        "currency": "EUR", "method": "bank_transfer"}, headers=H)
    assert pay.status_code == 201, pay.text
    assert pay.json()["reconciled_minor"] == DUE
    assert pay.json()["deal_id"] == deal["id"]
    fin = summary(ctx)
    assert fin["collected_total_minor"] == DUE  # unchanged, no double
    assert fin["outstanding_minor"] == 0
    inv = client.get(f"/api/v1/businesses/{ctx['biz']}/invoices/"
                     f"{invoice['id']}").json()
    assert inv["status"] == "paid" and inv["amount_paid_minor"] == DUE
    succeeded = [p for p in payments(ctx) if p["status"] == "succeeded"]
    assert len(succeeded) == 1
    assert get_deal(ctx, deal)["payment_status"] == "paid"


def test_invoice_paid_first_then_mark_deal_paid_no_double():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx))
    r = client.post(f"/api/v1/businesses/{ctx['biz']}/deals/{deal['id']}"
                    "/create-finance", headers=H)
    assert r.status_code == 201, r.text
    invoice = r.json()["invoice"]
    client.post(f"/api/v1/businesses/{ctx['biz']}/invoices/"
                f"{invoice['id']}/send", headers=H)
    # Partial invoice payment syncs the deal to partial.
    pay = client.post(f"/api/v1/businesses/{ctx['biz']}/payments", json={
        "invoice_id": invoice["id"], "amount_minor": 10000,
        "currency": "EUR", "method": "bank_transfer"}, headers=H)
    assert pay.status_code == 201, pay.text
    assert pay.json()["deal_id"] == deal["id"]
    got = get_deal(ctx, deal)
    assert got["payment_status"] == "partial"
    assert got["amount_paid_minor"] == 10000
    assert got["amount_outstanding_minor"] == DUE - 10000

    # Marking paid only tops up the remaining 250.00.
    r = mark(ctx, deal, {"payment_status": "paid",
                         "payment_method": "bank"})
    assert r.status_code == 200, r.text
    assert summary(ctx)["collected_total_minor"] == DUE
    deal_pays = [p for p in payments(ctx)
                 if p["source"] == "deal" and p["status"] == "succeeded"]
    assert len(deal_pays) == 1
    assert deal_pays[0]["amount_minor"] == DUE - 10000

    # Paying the rest of the invoice reconciles against the top-up.
    pay = client.post(f"/api/v1/businesses/{ctx['biz']}/payments", json={
        "invoice_id": invoice["id"], "amount_minor": DUE - 10000,
        "currency": "EUR", "method": "bank_transfer"}, headers=H)
    assert pay.status_code == 201, pay.text
    assert pay.json()["reconciled_minor"] == DUE - 10000
    assert summary(ctx)["collected_total_minor"] == DUE
    inv = client.get(f"/api/v1/businesses/{ctx['biz']}/invoices/"
                     f"{invoice['id']}").json()
    assert inv["status"] == "paid"


def test_move_to_won_and_create_won_with_payment_payload():
    ctx = fresh()
    deal = make_deal(ctx)
    won = win(ctx, deal, payment_status="paid", payment_method="card")
    assert won["payment_status"] == "paid"
    assert won["amount_paid_minor"] == DUE
    assert summary(ctx)["collected_total_minor"] == DUE

    ctx2 = fresh()
    created = make_deal(ctx2, stage="Won", payment_status="partial",
                        payment_amount_minor=5000, payment_method="cash")
    assert created["status"] == "won"
    assert created["payment_status"] == "partial"
    assert created["amount_outstanding_minor"] == DUE - 5000
    assert summary(ctx2)["collected_total_minor"] == 5000

    # Payment payload on a non-won deal is rejected.
    ctx3 = fresh()
    r = client.post(f"/api/v1/businesses/{ctx3['biz']}/deals", json={
        "title": "Open paid?", "pipeline_id": ctx3["pipe"]["id"],
        "stage_id": ctx3["stages"]["New Lead"]["id"], "currency": "EUR",
        "payment_status": "paid", "line_items": []}, headers=H)
    assert r.status_code == 422


def test_bulk_mark_paid_skips_non_won():
    ctx = fresh()
    d1 = win(ctx, make_deal(ctx, title="Bulk 1"))
    d2 = win(ctx, make_deal(ctx, title="Bulk 2"))
    d3 = make_deal(ctx, title="Bulk open")
    r = client.post(f"/api/v1/businesses/{ctx['biz']}/deals"
                    "/bulk-payment-status", json={
                        "deal_ids": [d1["id"], d2["id"], d3["id"],
                                     "missing-id"],
                        "payment_status": "paid",
                        "payment_method": "bank"}, headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["updated"] == 2 and body["skipped"] == 2
    by_id = {row["deal_id"]: row for row in body["results"]}
    assert by_id[d1["id"]]["ok"] and by_id[d1["id"]]["amount_paid_minor"] == DUE
    assert not by_id[d3["id"]]["ok"]
    assert summary(ctx)["collected_total_minor"] == 2 * DUE
    assert summary(ctx)["mrr_minor"] == 10000


def test_yearly_discount_due_and_mrr():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx, line_items=[
        {"name": "Yearly plan", "quantity": 1, "unit_price_minor": 48000,
         "interval": "yearly", "discount_percent": 25,
         "setup_fee_minor": 0}]))
    # First yearly period net of 25% discount is due; MRR is /12.
    assert deal["amount_due_minor"] == 36000
    assert mark(ctx, deal, {"payment_status": "paid"}).status_code == 200
    fin = summary(ctx)
    assert fin["collected_total_minor"] == 36000
    assert fin["mrr_minor"] == 3000


def _invite_client(ctx, role):
    # Direct user+membership (invite-accept is rate-limited in full suite).
    from app.db import SessionLocal
    from app.models import Membership, User
    from app.security import hash_password
    n = next(_counter)
    email = f"{role}-wonpaid-{n}@test.hu"
    db = SessionLocal()
    user = User(name=role.title(), email=email,
                password_hash=hash_password("Password123!"))
    db.add(user); db.flush()
    db.add(Membership(user_id=user.id, business_id=ctx["biz"], role=role))
    db.commit(); db.close()
    c = TestClient(app)
    r = c.post("/api/v1/auth/login",
               json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return c


def test_permissions_and_isolation():
    ctx = fresh()
    other = fresh()
    deal = win(ctx, make_deal(ctx))
    open_deal = make_deal(ctx, title="Still open")

    viewer = _invite_client(ctx, "viewer")
    assert mark(ctx, deal, {"payment_status": "paid"},
                who=viewer).status_code == 403
    # Viewer has no access to the other business at all.
    assert viewer.get(f"/api/v1/businesses/{other['biz']}/deals"
                      ).status_code == 404

    # Sales has deals.edit but not finance.edit; marking paid is the
    # sales workflow, so it works (audited), finance summary stays 403.
    sales = _invite_client(ctx, "sales")
    r = mark(ctx, deal, {"payment_status": "paid",
                         "payment_method": "bank"}, who=sales)
    assert r.status_code == 200, r.text
    assert sales.get(f"/api/v1/businesses/{ctx['biz']}/finance/summary"
                     ).status_code == 403
    assert summary(ctx)["collected_total_minor"] == DUE

    # Cross-business deal id is 404, open deal cannot be marked paid.
    r = client.post(f"/api/v1/businesses/{other['biz']}/deals/{deal['id']}"
                    "/payment-status", json={"payment_status": "unpaid"},
                    headers=H)
    assert r.status_code == 404
    assert mark(ctx, open_deal,
                {"payment_status": "paid"}).status_code == 422
    assert mark(ctx, deal,
                {"payment_status": "bogus"}).status_code == 422
    assert mark(ctx, deal, {"payment_status": "paid",
                            "payment_method": "barter"}).status_code == 422


def test_zero_value_paid_and_line_item_patch_resync():
    ctx = fresh()
    deal = win(ctx, make_deal(ctx, line_items=[
        {"name": "Free plan", "quantity": 1, "unit_price_minor": 0,
         "interval": "monthly", "setup_fee_minor": 0}]))
    r = mark(ctx, deal, {"payment_status": "paid"})
    assert r.status_code == 200, r.text
    assert r.json()["payment_status"] == "paid"
    assert payments(ctx) == []  # no zero payment row
    subs = subscriptions(ctx)
    assert len(subs) == 1 and subs[0]["status"] == "active"

    ctx2 = fresh()
    deal2 = win(ctx2, make_deal(ctx2))
    assert mark(ctx2, deal2, {"payment_status": "paid"}).status_code == 200
    # Raising the deal value after payment makes it partial again.
    r = client.patch(f"/api/v1/businesses/{ctx2['biz']}/deals/{deal2['id']}",
                     json={"line_items": [
                         {"name": "Majlis Monthly", "quantity": 1,
                          "unit_price_minor": 5000, "interval": "monthly",
                          "setup_fee_minor": 10000},
                         {"name": "Display install", "quantity": 1,
                          "unit_price_minor": 30000,
                          "interval": "one_time"}]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["payment_status"] == "partial"
    assert r.json()["amount_outstanding_minor"] == 10000
