"""Phase 6 tests: dashboard, funnel cohort math, lost reasons, forecast."""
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

    _state["KH"], _state["SW"] = biz("Phase6 Khutbif"), biz("Phase6 Sellwithmi")
    pipe = client.post(f"/api/v1/businesses/{_state['KH']}/pipelines", json={
        "name": "P6 Outreach", "is_default": True, "stages": [
            {"name": "New Lead", "probability": 10, "stale_after_days": 7},
            {"name": "Contacted", "probability": 30},
            {"name": "Trial", "probability": 80},
            {"name": "Won", "color": "#00B14F", "probability": 100, "is_won": True},
            {"name": "Lost", "color": "#DC2626", "probability": 0, "is_lost": True}]},
        headers=H).json()
    _state["pipe"] = pipe
    _state["stages"] = {s["name"]: s for s in pipe["stages"]}
    return _state


def kh():
    return setup()["KH"]


def sw():
    return setup()["SW"]


def make_deal(title, mrr=4000, one_time=9900, probability=10, close_days=None):
    payload = {"title": title, "pipeline_id": setup()["pipe"]["id"],
               "stage_id": setup()["stages"]["New Lead"]["id"],
               "owner_user_id": setup()["owner_id"], "currency": "EUR",
               "probability": probability,
               "line_items": [
                   {"name": "Majlis", "quantity": 1, "unit_price_minor": mrr,
                    "interval": "monthly"},
                   {"name": "Setup", "quantity": 1,
                    "unit_price_minor": one_time, "interval": "one_time"}]}
    if close_days is not None:
        payload["expected_close_date"] = (
            datetime.now(timezone.utc) + timedelta(days=close_days)).isoformat()
    r = client.post(f"/api/v1/businesses/{kh()}/deals", json=payload, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def move(deal, stage_name, exit_payload=None):
    payload = {"stage_id": setup()["stages"][stage_name]["id"]}
    if exit_payload:
        payload["exit"] = exit_payload
    r = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/move",
                    json=payload, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def build_history():
    if "deals" in _state:
        return _state["deals"]
    a = make_deal("A trial", probability=80, close_days=20)      # New->Contacted->Trial
    b = make_deal("B lost price", mrr=5000)                       # New->Contacted->Lost(price)
    c = make_deal("C stays new")                                  # New only
    d = make_deal("D won", mrr=3000)                              # New->Contacted->Trial->Won
    e = make_deal("E lost timing", mrr=2000)                      # New->Lost(timing) via exit
    move(a, "Contacted"); move(a, "Trial")
    move(b, "Contacted")
    move(b, "Lost", {"exit_type": "lost", "category": "price",
                     "note": "Too expensive for our mosque", "competitor": "OtherCRM"})
    move(d, "Contacted"); move(d, "Trial"); move(d, "Won")
    r = client.post(f"/api/v1/businesses/{kh()}/deals/{e['id']}/exit", json={
        "exit_type": "lost", "category": "timing", "note": "After Ramadan"},
        headers=H)
    assert r.status_code == 200, r.text
    # Manufacture durations: completed stays in New Lead (A,B,D) = 2,4,12 days;
    # C has currently been in New Lead for 10 days. E exited from New without
    # a stage move, so it has no completed-stay history row.
    from app.db import SessionLocal
    from app.models import Deal, DealStageHistory
    db = SessionLocal()
    leaving_new = (db.query(DealStageHistory)
                   .filter_by(business_id=kh(),
                              from_stage_id=setup()["stages"]["New Lead"]["id"])
                   .order_by(DealStageHistory.created_at).all())
    assert len(leaving_new) == 3
    for row, days in zip(leaving_new, [2, 4, 12]):
        row.duration_seconds = days * 86400
    deal_c = db.get(Deal, c["id"])
    deal_c.stage_entered_at = datetime.now(timezone.utc) - timedelta(days=10)
    db.commit(); db.close()
    _state["deals"] = {"a": a, "b": b, "c": c, "d": d, "e": e}
    return _state["deals"]


def test_funnel_cohort_conversion_lost_and_avg_days():
    build_history()
    r = client.get(f"/api/v1/businesses/{kh()}/analytics/funnel"
                   f"?pipeline_id={setup()['pipe']['id']}&period=30d")
    assert r.status_code == 200, r.text
    stages = {s["stage_name"]: s for s in r.json()["stages"]}
    new = stages["New Lead"]
    assert new["entered_in_period"] == 5 and new["current_count"] == 1  # C only; E exited lost in place
    # A,B,D entered Contacted; E exited from New; C stayed -> 3/5 = 60%
    assert new["converted_to_next"] == 3
    assert new["conversion_to_next_percent"] == 60.0
    assert new["exited_lost"] == 1
    # avg days = (2+4+12 completed + 10 current) / 4 = 7.0
    assert new["avg_days_in_stage"] == 7.0
    assert new["avg_completed_days"] == 6.0
    assert new["mrr_minor"] == 4000  # only C, open in New
    contacted = stages["Contacted"]
    assert contacted["entered_in_period"] == 3 and contacted["current_count"] == 0
    assert contacted["converted_to_next"] == 2  # A and D to Trial
    assert contacted["conversion_to_next_percent"] == 66.7
    assert contacted["exited_lost"] == 1        # B lost from Contacted
    trial = stages["Trial"]
    assert trial["entered_in_period"] == 2 and trial["current_count"] == 1
    assert trial["converted_to_next"] == 1      # D to Won
    assert trial["conversion_to_next_percent"] == 50.0
    assert trial["mrr_minor"] == 4000           # A
    assert stages["Won"]["current_count"] == 1
    assert stages["Won"]["conversion_to_next_percent"] is None
    # Funnel ends at Won: no Lost segment in stages at all.
    assert "Lost" not in stages
    assert [s["stage_name"] for s in r.json()["stages"]][-1] == "Won"
    assert r.json()["totals"]["exited_lost_in_period"] == 2
    # Lost is a separate counter, not a funnel segment: current lost,
    # period exits, closed-outcome rate (2 lost / (1 won + 2 lost)),
    # current lost covers B (in Lost stage) + E (exit-only, still in
    # New Lead): 7000 MRR + 19800 one-time. Top reasons below.
    lost = r.json()["lost_summary"]
    assert lost["stage_name"] == "Lost" and lost["current_count"] == 2
    assert lost["lost_in_period"] == 2 and lost["won_entered_in_period"] == 1
    assert lost["lost_rate_percent"] == 66.7
    assert lost["mrr_minor"] == 7000 and lost["one_time_minor"] == 19800
    assert {x["reason_name"]: x["count"] for x in lost["top_reasons"]} == {
        "Price": 1, "Timing": 1}
    # Funnel totals exclude the lost stage (2 New + 1 Trial + 1 Won).
    assert r.json()["totals"]["current_deals"] == 3
    # date range filtering: a past window sees no entries
    past = client.get(f"/api/v1/businesses/{kh()}/analytics/funnel"
                      f"?pipeline_id={setup()['pipe']['id']}"
                      "&date_from=2020-01-01T00:00:00Z&date_to=2020-02-01T00:00:00Z")
    assert past.status_code == 200
    assert past.json()["stages"][0]["entered_in_period"] == 0
    # invalid period rejected
    assert client.get(f"/api/v1/businesses/{kh()}/analytics/funnel"
                      "?period=banana").status_code == 422
    # CSV export
    csv_r = client.get(f"/api/v1/businesses/{kh()}/analytics/funnel"
                       f"?pipeline_id={setup()['pipe']['id']}&format=csv")
    assert csv_r.status_code == 200 and "stage_name" in csv_r.text
    assert "New Lead" in csv_r.text


def test_lost_reason_analysis_grouping_value_and_ai_payload():
    build_history()
    r = client.get(f"/api/v1/businesses/{kh()}/analytics/lost-reasons?period=90d")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total_exits"] == 2
    by_cat = {row["category"]: row for row in data["by_reason"]}
    assert by_cat["price"]["count"] == 1 and by_cat["price"]["percent"] == 50.0
    assert by_cat["price"]["lost_mrr_minor"] == 5000
    assert by_cat["price"]["lost_one_time_minor"] == 9900
    assert by_cat["timing"]["lost_mrr_minor"] == 2000
    by_stage = {row["stage_name"]: row for row in data["by_stage"]}
    assert by_stage["Contacted"]["count"] == 1
    assert by_stage["New Lead"]["count"] == 1
    assert data["by_pipeline"][0]["count"] == 2
    assert sum(m["count"] for m in data["trend_by_month"]) == 2
    notes = " ".join(n["note"] or "" for n in data["sample_notes"])
    assert "Too expensive" in notes and "After Ramadan" in notes
    assert data["ai_payload"]["status"] == "ready_for_phase_11"
    assert data["ai_payload"]["total_exits"] == 2
    # pipeline filter + isolation
    other = client.get(f"/api/v1/businesses/{sw()}/analytics/lost-reasons?period=90d")
    assert other.json()["total_exits"] == 0
    csv_r = client.get(f"/api/v1/businesses/{kh()}/analytics/lost-reasons?format=csv")
    assert "lost_mrr_minor" in csv_r.text


def test_forecast_weighted_best_worst():
    build_history()
    r = client.get(f"/api/v1/businesses/{kh()}/analytics/forecast")
    assert r.status_code == 200, r.text
    totals = r.json()["totals_by_currency"]["EUR"]
    # Open deals: A (€40 MRR @80%, close +20d) and C (€40 @10%, no date)
    assert totals["deal_count"] == 2
    assert totals["gross_mrr_minor"] == 8000
    assert totals["weighted_mrr_minor"] == 3200 + 400
    assert totals["commit_mrr_minor"] == 4000  # only A >= 70%
    months = {row["month"]: row for row in r.json()["by_month"]}
    assert months["no_date"]["gross_mrr_minor"] == 4000
    dated = [row for key, row in months.items() if key != "no_date"]
    assert len(dated) == 1 and dated[0]["best_case_mrr_minor"] == 4000
    assert dated[0]["worst_case_mrr_minor"] == 4000
    assert r.json()["by_owner"][0]["weighted_mrr_minor"] == 3600


def test_dashboard_kpis_reconcile_with_finance():
    build_history()
    # Subscription €40/mo + invoice paid €139 + expense €20 in Khutbif.
    sub = client.post(f"/api/v1/businesses/{kh()}/subscriptions", json={
        "name": "Majlis P6", "interval": "monthly", "unit_price_minor": 4000,
        "currency": "EUR", "status": "active", "create_first_invoice": False},
        headers=H)
    assert sub.status_code == 201, sub.text
    inv = client.post(f"/api/v1/businesses/{kh()}/invoices", json={
        "currency": "EUR", "line_items": [
            {"name": "Setup + first month", "quantity": 1,
             "unit_price_minor": 13900, "vat_rate_bps": 0}]}, headers=H).json()
    client.post(f"/api/v1/businesses/{kh()}/invoices/{inv['id']}/send", headers=H)
    pay = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "invoice_id": inv["id"], "amount_minor": 13900, "currency": "EUR",
        "method": "bank_transfer", "status": "succeeded",
        "owner_user_id": setup()["owner_id"]}, headers=H)
    assert pay.status_code == 201, pay.text
    exp = client.post(f"/api/v1/businesses/{kh()}/expenses", json={
        "category": "Hosting", "amount_minor": 2000, "currency": "EUR"}, headers=H)
    assert exp.status_code == 201, exp.text

    r = client.get(f"/api/v1/businesses/{kh()}/analytics/dashboard?period=30d")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["mrr_minor"] == 4000 and d["arr_minor"] == 48000
    assert d["collected_minor"] == 13900
    assert d["one_time_collected_minor"] == 13900
    assert d["profit_minor"] == 13900 - 2000
    assert d["kpis"]["active_subscriptions"] == 1
    assert d["kpis"]["open_deals"] == 2
    assert d["kpis"]["won_in_period"] == 1 and d["kpis"]["lost_in_period"] == 2
    assert d["kpis"]["win_rate_percent"] == 33.3
    assert d["kpis"]["stale_deals"] == 1  # C in New Lead 10d > 7d stale
    assert d["kpis"]["tasks_due"] == 0  # Phase 10: live task counts, none seeded here
    assert d["marketing"]["status"] == "not_configured"
    assert d["marketing"]["emails_sent"] is None
    assert len(d["revenue_series_12m"]) == 12
    assert d["revenue_series_12m"][-1]["total_minor"] == 13900
    assert d["revenue_by_business"][0]["amount_minor"] == 13900
    assert d["revenue_by_person"][0]["amount_minor"] == 13900
    assert d["recent_activity"]
    # reconcile with finance summary
    fin = client.get(f"/api/v1/businesses/{kh()}/finance/summary").json()
    assert fin["mrr_minor"] == d["mrr_minor"]
    assert fin["collected_total_minor"] == d["collected_minor"]
    # all-businesses dashboard includes Khutbif numbers
    all_d = client.get("/api/v1/analytics/dashboard?period=30d").json()
    assert all_d["collected_minor"] >= 13900
    assert kh() in all_d["business_ids"]


def test_analytics_permissions_and_isolation():
    build_history()
    # Invite a viewer to Khutbif only, and a sales user to Khutbif.
    from app.db import SessionLocal
    from app.models import ActionToken
    from app.security import hash_token
    db = SessionLocal()
    for email, role, token in [("viewer6@test.hu", "viewer", "p6-viewer-token"),
                               ("sales6@test.hu", "sales", "p6-sales-token")]:
        db.add(ActionToken(kind="invite", email=email, token_hash=hash_token(token),
                           business_id=kh(), role=role,
                           expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    db.commit(); db.close()
    viewer = TestClient(app)
    assert viewer.post("/api/v1/auth/invite/accept", json={
        "token": "p6-viewer-token", "name": "Viewer6",
        "password": "Password123!"}).status_code == 200
    # viewer has deals.view: funnel OK, but dashboard finance is redacted
    assert viewer.get(f"/api/v1/businesses/{kh()}/analytics/funnel").status_code == 200
    dash = viewer.get(f"/api/v1/businesses/{kh()}/analytics/dashboard").json()
    assert dash["finance_access"] is False and dash["mrr_minor"] == 0
    assert dash["collected_minor"] == 0
    # isolation: other business is 404 everywhere
    for path in ["analytics/dashboard", "analytics/funnel",
                 "analytics/lost-reasons", "analytics/forecast"]:
        assert viewer.get(f"/api/v1/businesses/{sw()}/{path}").status_code == 404, path
    # all-businesses lost reasons only include viewer's businesses
    all_lost = viewer.get("/api/v1/analytics/lost-reasons?period=90d").json()
    assert all_lost["business_ids"] == [kh()]
    sales = TestClient(app)
    assert sales.post("/api/v1/auth/invite/accept", json={
        "token": "p6-sales-token", "name": "Sales6",
        "password": "Password123!"}).status_code == 200
    sales_dash = sales.get(f"/api/v1/businesses/{kh()}/analytics/dashboard").json()
    assert sales_dash["finance_access"] is False  # sales has no finance.view
    assert sales_dash["kpis"]["open_deals"] == 2  # pipeline KPIs still visible
